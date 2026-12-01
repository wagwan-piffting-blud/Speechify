/* spfy_sapi64.dll - 64-bit SAPI shim for the Speechify engine. */

#define INITGUID 1

#include <windows.h>
#include <objbase.h>
#include <olectl.h>
#include <shlobj.h>
#include <sapi.h>
#include <stdio.h>
#include "sapi_tmp_path.h"
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <wchar.h>

#include "sapiddk_min.h"
#include "sapi_phone_table.h"
#include "sapi_frag_merge.h"
#include "sapi_voice_lang.h"
#include "pitch_shift.h"
#include "time_stretch.h"

#include <math.h>

static HMODULE g_hModule = NULL;
static LONG    g_dll_refs = 0;


typedef struct {
    ISpTTSEngine       tts_iface;
    ISpObjectWithToken token_iface;
    LONG               refcount;
    ISpObjectToken    *pToken;
    WCHAR              voice_name[64];
    WCHAR              voice_lang[16];
    int                voice_resolved;
    /* Speechify 2 mode: requested by a .s2m-enable file in the voice folder
     * or SPFY_2_MODE=1 (SPFY_2_MODE=0 wins); the model beside the voice
     * never switches it on by itself. s2m16 when <name>16.vdb is there. */
    int                s2m, s2m16;
} SpfyEngine64;

#define IMPL_FROM_TTS(p)   ((SpfyEngine64 *)(((char *)(p)) - offsetof(SpfyEngine64, tts_iface)))
#define IMPL_FROM_TOKEN(p) ((SpfyEngine64 *)(((char *)(p)) - offsetof(SpfyEngine64, token_iface)))

static HRESULT impl_query(SpfyEngine64 *impl, REFIID riid, void **ppv)
{
    if (!ppv) return E_POINTER;
    *ppv = NULL;
    if (IsEqualIID(riid, &IID_IUnknown)
        || IsEqualIID(riid, &IID_ISpTTSEngine)) {
        *ppv = &impl->tts_iface;
    } else if (IsEqualIID(riid, &IID_ISpObjectWithToken)) {
        *ppv = &impl->token_iface;
    } else {
        return E_NOINTERFACE;
    }
    InterlockedIncrement(&impl->refcount);
    return S_OK;
}
static ULONG impl_addref(SpfyEngine64 *impl)
{
    return (ULONG)InterlockedIncrement(&impl->refcount);
}
static ULONG impl_release(SpfyEngine64 *impl)
{
    LONG r = InterlockedDecrement(&impl->refcount);
    if (r == 0) {
        if (impl->pToken) ISpObjectToken_Release(impl->pToken);
        free(impl);
        InterlockedDecrement(&g_dll_refs);
    }
    return (ULONG)r;
}


static int get_documents_speechify(WCHAR *out, size_t out_n)
{
    WCHAR docs[MAX_PATH] = {0};
    if (FAILED(SHGetFolderPathW(NULL, CSIDL_PERSONAL, NULL,
                                 SHGFP_TYPE_CURRENT, docs))) return 0;
    return _snwprintf(out, out_n - 1, L"%ls\\Speechify", docs) > 0;
}

static int read_voice_name_w(ISpObjectToken *tok, WCHAR *out, size_t out_n)
{
    LPWSTR pw = NULL;
    HRESULT hr = ISpObjectToken_GetStringValue(tok, L"VoiceName", &pw);
    if (FAILED(hr) || !pw) {
        if (pw) CoTaskMemFree(pw);
        hr = ISpObjectToken_GetStringValue(tok, NULL, &pw);
        if (FAILED(hr) || !pw) return 0;
    }
    wcsncpy(out, pw, out_n - 1);
    out[out_n - 1] = 0;
    CoTaskMemFree(pw);
    return 1;
}


typedef struct {
    ULONG offset;
    ULONG length;
    int   sentence_start;
} word_pos_t;

static word_pos_t *scan_words(const WCHAR *w, int wlen, ULONG *out_n,
                              ULONG **out_sent_starts, ULONG *out_sent_n)
{
    ULONG nw = 0, ns = 0;
    int in_w = 0, sent_armed = 1;
    for (int i = 0; i < wlen; ++i) {
        WCHAR c = w[i];
        int ws = (c == L' ' || c == L'\t' || c == L'\n' || c == L'\r');
        if (ws) { in_w = 0; continue; }
        if (!in_w) { in_w = 1; ++nw; if (sent_armed) { ++ns; sent_armed = 0; } }
        if (c == L'.' || c == L'!' || c == L'?') sent_armed = 1;
    }
    word_pos_t *out = (word_pos_t *)malloc(sizeof *out * (nw + 1));
    ULONG       *ss = (ULONG       *)malloc(sizeof *ss * (ns + 1));
    if (!out || !ss) { free(out); free(ss); return NULL; }
    ULONG wi = 0, si = 0;
    in_w = 0; sent_armed = 1;
    int start = 0;
    for (int i = 0; i < wlen; ++i) {
        WCHAR c = w[i];
        int ws = (c == L' ' || c == L'\t' || c == L'\n' || c == L'\r');
        if (ws) {
            if (in_w) out[wi - 1].length = (ULONG)(i - start);
            in_w = 0;
            continue;
        }
        if (!in_w) {
            in_w = 1; start = i;
            out[wi].offset = (ULONG)i;
            out[wi].sentence_start = sent_armed ? 1 : 0;
            if (sent_armed) { ss[si++] = wi; sent_armed = 0; }
            ++wi;
        }
        if (c == L'.' || c == L'!' || c == L'?') sent_armed = 1;
    }
    if (in_w) out[wi - 1].length = (ULONG)(wlen - start);
    *out_n = wi;
    *out_sent_starts = ss;
    *out_sent_n      = si;
    return out;
}


/* Look for spfy_synth.exe in the same directory as this 64-bit DLL. */
static int locate_synth_exe(WCHAR *out, size_t out_n)
{
    WCHAR mod[MAX_PATH] = {0};
    if (GetModuleFileNameW(g_hModule, mod, MAX_PATH)) {
        WCHAR *slash = wcsrchr(mod, L'\\');
        if (slash) {
            *slash = 0;
            _snwprintf(out, out_n - 1, L"%ls\\spfy_synth.exe", mod);
            if (GetFileAttributesW(out) != INVALID_FILE_ATTRIBUTES) return 1;
        }
    }
    _snwprintf(out, out_n - 1,
        L"C:\\tmp\\spfy_build32\\src\\cli\\spfy_synth.exe");
    if (GetFileAttributesW(out) != INVALID_FILE_ATTRIBUTES) return 1;
    return 0;
}

/* The voice folder: %SPFY_SAPI_VOICE_ROOT%\<name> when set (a test harness
 * loading a copy without registering anything), else
 * <Documents>\Speechify\<lang>\<name>. */
static int voice_dir_w(const WCHAR *name, const WCHAR *lang, WCHAR *out,
                       size_t out_n)
{
    WCHAR root[MAX_PATH] = {0};
    DWORD n = GetEnvironmentVariableW(L"SPFY_SAPI_VOICE_ROOT", root, MAX_PATH);
    if (n == 0 || n >= MAX_PATH) {
        WCHAR project[MAX_PATH];
        if (!get_documents_speechify(project, MAX_PATH)) return 0;
        _snwprintf(root, MAX_PATH - 1, L"%ls\\%ls", project, lang);
    }
    _snwprintf(out, out_n - 1, L"%ls\\%ls", root, name);
    return 1;
}

/* The helper refused to speak: Speechify 2 mode asked for and the voice's
 * model unusable. A message box says why (the helper's own words, in the
 * file), once per reason in this process (SPFY_SAPI_NO_MSGBOX=1: no box, for
 * unattended hosts). */
static void s2m_model_box(const WCHAR *err_path)
{
    static char shown[768];
    char why[768] = {0}, msg[1024];
    DWORD got = 0;
    HANDLE h = CreateFileW(err_path, GENERIC_READ, FILE_SHARE_READ, NULL,
                           OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (h != INVALID_HANDLE_VALUE) {
        if (!ReadFile(h, why, sizeof why - 1, &got, NULL)) got = 0;
        CloseHandle(h);
    }
    why[got] = 0;
    if (!why[0]) _snprintf(why, sizeof why - 1, "the voice's model cannot be used");
    if (strcmp(shown, why) == 0
            || GetEnvironmentVariableW(L"SPFY_SAPI_NO_MSGBOX", NULL, 0) != 0)
        return;
    memcpy(shown, why, sizeof shown);
    _snprintf(msg, sizeof msg - 1,
              "Speechify 2 mode cannot speak with this voice:\n\n%s.\n\n"
              "Nothing is spoken until the model is there, or the mode is off.", why);
    msg[sizeof msg - 1] = 0;
    MessageBoxA(NULL, msg, "spfy: Speechify 2 mode",
                MB_OK | MB_ICONERROR | MB_SETFOREGROUND | MB_TOPMOST);
}

/* Run spfy_synth.exe synchronously. */
static int run_synth_subprocess(const WCHAR *exe, const SpfyEngine64 *impl,
                                const char  *utf8_text,
                                const WCHAR *out_wav,
                                const WCHAR *out_events,
                                float        selection_st)
{
    const WCHAR *voice_name = impl->voice_name;
    WCHAR project[MAX_PATH], vdir[MAX_PATH] = {0};
    if (!get_documents_speechify(project, MAX_PATH)) return -1;
    if (!voice_dir_w(voice_name, impl->voice_lang, vdir, MAX_PATH)) return -1;

    WCHAR vin[MAX_PATH], vdb[MAX_PATH], vcf[MAX_PATH];
    WCHAR hpc[MAX_PATH], vocab[MAX_PATH], tab_a[MAX_PATH], tab_b[MAX_PATH];
    _snwprintf(vin,   MAX_PATH, L"%ls\\%ls.vin",  vdir, voice_name);
    _snwprintf(vdb,   MAX_PATH, L"%ls\\%ls%ls.vdb", vdir, voice_name,
               impl->s2m16 ? L"16" : L"8");
    _snwprintf(vcf,   MAX_PATH, L"%ls\\%ls.vcf",  vdir, voice_name);
    /* Empty hpclass arg -> spfy_synth derives the table from this voice's
     * own VIN. */
    hpc[0] = L'\0';
    _snwprintf(vocab, MAX_PATH, L"%ls\\spfy\\build\\fe_symbol_table.json", project);
    _snwprintf(tab_a, MAX_PATH, L"%ls\\spfy\\data\\fe_tables_a", project);
    _snwprintf(tab_b, MAX_PATH, L"%ls\\spfy\\data\\fe_tables",   project);

    int wn = MultiByteToWideChar(CP_UTF8, 0, utf8_text, -1, NULL, 0);
    if (wn <= 0) return -1;
    WCHAR *wtxt = (WCHAR *)malloc((size_t)wn * sizeof(WCHAR));
    if (!wtxt) return -1;
    MultiByteToWideChar(CP_UTF8, 0, utf8_text, -1, wtxt, wn);

    size_t cmd_cap = (size_t)wn + MAX_PATH * 9 + 96;
    WCHAR *cmd = (WCHAR *)malloc(cmd_cap * sizeof(WCHAR));
    if (!cmd) { free(wtxt); return -1; }
    _snwprintf(cmd, cmd_cap,
        L"\"%ls\" \"%ls\" \"%ls\" \"%ls\" \"%ls\" \"%ls\" \"%ls\" \"%ls\" \"%ls\" \"%ls\"%ls%ls",
        exe, vin, vdb, vcf, hpc, vocab, tab_a, tab_b, wtxt, out_wav,
        impl->s2m ? L" --s2m" : L"", impl->s2m16 ? L" --16k" : L"");
    free(wtxt);

    LPWCH base_env = GetEnvironmentStringsW();
    size_t base_n = 0;
    {
        const WCHAR *p = base_env;
        while (*p) { size_t l = wcslen(p) + 1; base_n += l; p += l; }
        base_n += 1;
    }
    WCHAR wev_var[MAX_PATH + 64];
    int wev_len = _snwprintf(wev_var, MAX_PATH + 64,
                              L"SPFY_WORD_EVENTS_FILE=%ls", out_events);
    WCHAR pit_var[64];
    int pit_len = 0;
    if (selection_st != 0.0f) {
        pit_len = _snwprintf(pit_var, 64, L"SPFY_PITCH_SEMITONES=%.3f",
                             (double)selection_st);
    }
    /* A Speechify 2 mode model problem comes back in this file, exit code 3. */
    WCHAR err_path[MAX_PATH + 8];
    WCHAR err_var[MAX_PATH + 64];
    _snwprintf(err_path, MAX_PATH + 7, L"%ls.err", out_wav);
    err_path[MAX_PATH + 7] = 0;
    int err_len = _snwprintf(err_var, MAX_PATH + 64,
                              L"SPFY_S2M_ERROR_FILE=%ls", err_path);
    size_t total = base_n + (size_t)wev_len + 1 + (size_t)err_len + 1
                 + (size_t)(pit_len ? pit_len + 1 : 0) + 1;
    WCHAR *env = (WCHAR *)malloc(total * sizeof(WCHAR));
    if (!env) { FreeEnvironmentStringsW(base_env); free(cmd); return -1; }
    {
        WCHAR *dst = env;
        const WCHAR *src = base_env;
        while (*src) {
            size_t l = wcslen(src) + 1;
            memcpy(dst, src, l * sizeof(WCHAR));
            dst += l; src += l;
        }
        memcpy(dst, wev_var, ((size_t)wev_len + 1) * sizeof(WCHAR));
        dst += wev_len + 1;
        memcpy(dst, err_var, ((size_t)err_len + 1) * sizeof(WCHAR));
        dst += err_len + 1;
        if (pit_len) {
            memcpy(dst, pit_var, ((size_t)pit_len + 1) * sizeof(WCHAR));
            dst += pit_len + 1;
        }
        *dst = 0;
    }
    FreeEnvironmentStringsW(base_env);

    STARTUPINFOW si = {0};
    si.cb = sizeof si;
    si.dwFlags = STARTF_USESHOWWINDOW;
    si.wShowWindow = SW_HIDE;
    PROCESS_INFORMATION pi = {0};
    BOOL ok = CreateProcessW(NULL, cmd, NULL, NULL, FALSE,
                              CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT,
                              env, NULL, &si, &pi);
    free(cmd);
    free(env);
    if (!ok) return -1;
    WaitForSingleObject(pi.hProcess, 30000);
    DWORD exit_code = 1;
    GetExitCodeProcess(pi.hProcess, &exit_code);
    CloseHandle(pi.hProcess);
    CloseHandle(pi.hThread);
    if (exit_code == 3) s2m_model_box(err_path);
    DeleteFileW(err_path);
    return (int)exit_code;
}


/* Stream a fragment's rendered WAV to the SAPI site with optional gain +
 * word/sentence boundary events. */
static HRESULT stream_wav_with_events(ISpTTSEngineSite *site,
                                      const WCHAR *wav_path,
                                      const WCHAR *evt_path,
                                      const word_pos_t *words,
                                      ULONG word_n,
                                      uint64_t audio_base,
                                      ULONG    text_base,
                                      float    volume_gain,
                                      float    rate_factor,
                                      uint64_t *cum_samples_out)
{
    HANDLE eh = CreateFileW(evt_path, GENERIC_READ, FILE_SHARE_READ, NULL,
                             OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    ULONG *evt_sample_off = NULL;
    ULONG  evt_n = 0;
    if (eh != INVALID_HANDLE_VALUE) {
        DWORD sz = GetFileSize(eh, NULL);
        char *buf = (char *)malloc((size_t)sz + 1);
        DWORD got = 0;
        if (buf && ReadFile(eh, buf, sz, &got, NULL)) {
            buf[got] = 0;
            ULONG lines = 0;
            for (char *p = buf; *p; ++p) if (*p == '\n') ++lines;
            evt_sample_off = (ULONG *)malloc(sizeof(ULONG) * (lines + 1));
            if (evt_sample_off) {
                char *p = buf;
                while (*p) {
                    char *eol = strchr(p, '\n');
                    if (!eol) eol = p + strlen(p);
                    char save = *eol; *eol = 0;
                    ULONG s = (ULONG)strtoul(p, NULL, 10);
                    if (rate_factor != 1.0f && rate_factor > 0.0f) {
                        s = (ULONG)((double)s / (double)rate_factor + 0.5);
                    }
                    evt_sample_off[evt_n++] = s;
                    *eol = save;
                    if (!*eol) break;
                    p = eol + 1;
                }
            }
        }
        free(buf);
        CloseHandle(eh);
    }

    HANDLE wh = CreateFileW(wav_path, GENERIC_READ, FILE_SHARE_READ, NULL,
                             OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (wh == INVALID_HANDLE_VALUE) { free(evt_sample_off); return E_FAIL; }
    BYTE hdr[44];
    DWORD got = 0;
    ReadFile(wh, hdr, 44, &got, NULL);

    HRESULT hr = S_OK;
    ULONG samples_written = 0;
    ULONG ei = 0;
    int   apply_gain = (volume_gain < 0.999f || volume_gain > 1.001f);
    BYTE  chunk[4096];
    BYTE  scaled[4096];
    /* Heartbeat phoneme events every 100 ms keep Balabolka & other SAPI
     * consumers from cutting the audio buffer mid-stream when no natural
     * word events fire (e.g. */
    const ULONG HEARTBEAT_SAMPLES = 800u;
    ULONG next_phone_evt = HEARTBEAT_SAMPLES;
    for (;;) {
        if (FAILED(hr)) break;
        DWORD acts = ISpTTSEngineSite_GetActions(site);
        if (acts & SPVES_ABORT) break;
        while (ei < evt_n && evt_sample_off[ei] <= samples_written
               && ei < word_n) {
            ULONGLONG byte_off = (audio_base + samples_written) * 2u;
            if (words[ei].sentence_start) {
                SPEVENT sev = {0};
                sev.eEventId            = SPEI_SENTENCE_BOUNDARY;
                sev.elParamType         = SPET_LPARAM_IS_UNDEFINED;
                sev.ullAudioStreamOffset = byte_off;
                sev.wParam = (WPARAM)words[ei].length;
                sev.lParam = (LPARAM)(text_base + words[ei].offset);
                site->lpVtbl->AddEvents(site, &sev, 1);
            }
            SPEVENT wev = {0};
            wev.eEventId            = SPEI_WORD_BOUNDARY;
            wev.elParamType         = SPET_LPARAM_IS_UNDEFINED;
            wev.ullAudioStreamOffset = byte_off;
            wev.wParam = (WPARAM)words[ei].length;
            wev.lParam = (LPARAM)(text_base + words[ei].offset);
            site->lpVtbl->AddEvents(site, &wev, 1);
            ei++;
        }
        DWORD r = 0;
        if (!ReadFile(wh, chunk, sizeof chunk, &r, NULL) || r == 0) break;
        const void *out_buf = chunk;
        if (apply_gain) {
            const int16_t *in = (const int16_t *)chunk;
            int16_t       *out = (int16_t *)scaled;
            DWORD nsamp = r / 2u;
            for (DWORD i = 0; i < nsamp; ++i) {
                float v = (float)in[i] * volume_gain;
                if (v >  32767.0f) v =  32767.0f;
                if (v < -32768.0f) v = -32768.0f;
                out[i] = (int16_t)v;
            }
            out_buf = scaled;
        }
        ULONG written = 0;
        hr = site->lpVtbl->Write(site, out_buf, r, &written);
        samples_written += r / 2u;
        while (samples_written >= next_phone_evt) {
            SPEVENT pev = {0};
            pev.eEventId            = SPEI_PHONEME;
            pev.elParamType         = SPET_LPARAM_IS_UNDEFINED;
            pev.ullAudioStreamOffset = (audio_base + next_phone_evt) * 2u;
            pev.wParam = (WPARAM)100;
            pev.lParam = 0;
            site->lpVtbl->AddEvents(site, &pev, 1);
            next_phone_evt += HEARTBEAT_SAMPLES;
        }
    }
    CloseHandle(wh);
    free(evt_sample_off);
    if (cum_samples_out) *cum_samples_out += samples_written;
    return hr;
}

/* Emit `n_samples` of zeros to the SAPI site - used for SilenceMSecs +
 * SPVA_Silence. */
static HRESULT emit_silence64(ISpTTSEngineSite *site, ULONG n_samples,
                              uint64_t *cum_samples)
{
    static const int16_t zeros[1024] = {0};
    HRESULT hr = S_OK;
    while (n_samples > 0 && SUCCEEDED(hr)) {
        DWORD acts = ISpTTSEngineSite_GetActions(site);
        if (acts & SPVES_ABORT) return E_ABORT;
        ULONG k = n_samples > 1024 ? 1024 : n_samples;
        ULONG written = 0;
        hr = site->lpVtbl->Write(site, zeros, k * (ULONG)sizeof(int16_t),
                                  &written);
        if (cum_samples) *cum_samples += k;
        n_samples -= k;
    }
    return hr;
}

static void emit_bookmark64(ISpTTSEngineSite *site, uint64_t cum_samples,
                            const SPVTEXTFRAG *f)
{
    SPEVENT ev = {0};
    ev.eEventId             = SPEI_TTS_BOOKMARK;
    ev.elParamType          = SPET_LPARAM_IS_STRING;
    ev.ullAudioStreamOffset = cum_samples * 2u;
    static WCHAR name_buf[256];
    ULONG nlen = f->ulTextLen;
    if (nlen >= 255) nlen = 255;
    if (f->pTextStart) memcpy(name_buf, f->pTextStart, nlen * sizeof(WCHAR));
    name_buf[nlen] = 0;
    ev.lParam = (LPARAM)name_buf;
    ev.wParam = (WPARAM)_wtoi(name_buf);
    site->lpVtbl->AddEvents(site, &ev, 1);
}


static HRESULT STDMETHODCALLTYPE
tts_QueryInterface(ISpTTSEngine *This, REFIID riid, void **ppv)
{ return impl_query(IMPL_FROM_TTS(This), riid, ppv); }
static ULONG STDMETHODCALLTYPE tts_AddRef(ISpTTSEngine *This)
{ return impl_addref(IMPL_FROM_TTS(This)); }
static ULONG STDMETHODCALLTYPE tts_Release(ISpTTSEngine *This)
{ return impl_release(IMPL_FROM_TTS(This)); }

/* (A whole-utterance frags_to_utf8() lived here. */

/* Read the WAV at `path`, pitch-shift its int16 data section by `semitones`
 * (TD-PSOLA, duration-preserving), and write it back over the same file. */
static void psola_shift_wav_inplace(const WCHAR *path, float semitones)
{
    HANDLE h = CreateFileW(path, GENERIC_READ | GENERIC_WRITE,
                            0, NULL, OPEN_EXISTING,
                            FILE_ATTRIBUTE_NORMAL, NULL);
    if (h == INVALID_HANDLE_VALUE) return;
    DWORD sz = GetFileSize(h, NULL);
    if (sz <= 44) { CloseHandle(h); return; }
    /* WAV header is 44 bytes for our PCM mono format; sample rate sits at
     * offset 24 (uint32 LE). */
    BYTE hdr[44];
    DWORD got = 0;
    if (!ReadFile(h, hdr, 44, &got, NULL) || got != 44) {
        CloseHandle(h); return;
    }
    uint32_t sr = (uint32_t)hdr[24]
                | ((uint32_t)hdr[25] << 8)
                | ((uint32_t)hdr[26] << 16)
                | ((uint32_t)hdr[27] << 24);
    size_t n_samples = (sz - 44) / 2;
    int16_t *buf = (int16_t *)malloc(n_samples * sizeof(int16_t));
    if (!buf) { CloseHandle(h); return; }
    if (!ReadFile(h, buf, (DWORD)(n_samples * 2), &got, NULL)
        || got != n_samples * 2) {
        free(buf); CloseHandle(h); return;
    }
    int16_t *shifted = (int16_t *)malloc(n_samples * sizeof(int16_t));
    if (!shifted) { free(buf); CloseHandle(h); return; }
    int rc = spfy_pitch_shift_block(buf, n_samples, shifted,
                                     semitones, (int)sr);
    free(buf);
    if (rc != 0) { free(shifted); CloseHandle(h); return; }
    SetFilePointer(h, 44, NULL, FILE_BEGIN);
    DWORD wrote = 0;
    WriteFile(h, shifted, (DWORD)(n_samples * 2), &wrote, NULL);
    free(shifted);
    CloseHandle(h);
}

/* WSOLA time-stretch the WAV at `path` by `factor` (in-place). */
static void rate_stretch_wav_inplace(const WCHAR *path, float factor)
{
    HANDLE h = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ, NULL,
                            OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (h == INVALID_HANDLE_VALUE) return;
    DWORD sz = GetFileSize(h, NULL);
    if (sz <= 44) { CloseHandle(h); return; }
    BYTE hdr[44];
    DWORD got = 0;
    if (!ReadFile(h, hdr, 44, &got, NULL) || got != 44) {
        CloseHandle(h); return;
    }
    uint32_t sr = (uint32_t)hdr[24] | ((uint32_t)hdr[25] << 8)
                | ((uint32_t)hdr[26] << 16) | ((uint32_t)hdr[27] << 24);
    size_t n_in = (sz - 44) / 2;
    int16_t *buf = (int16_t *)malloc(n_in * sizeof(int16_t));
    if (!buf) { CloseHandle(h); return; }
    if (!ReadFile(h, buf, (DWORD)(n_in * 2), &got, NULL)
        || got != n_in * 2) {
        free(buf); CloseHandle(h); return;
    }
    CloseHandle(h);

    int16_t *out = NULL;
    size_t   n_out = 0;
    int rc = spfy_time_stretch_block(buf, n_in, &out, &n_out,
                                      factor, (int)sr);
    free(buf);
    if (rc != 0) { free(out); return; }

    h = CreateFileW(path, GENERIC_WRITE, 0, NULL,
                    CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (h == INVALID_HANDLE_VALUE) { free(out); return; }
    uint32_t data_sz = (uint32_t)(n_out * 2u);
    uint32_t riff_sz = 36u + data_sz;
    hdr[4]  = (BYTE)(riff_sz & 0xFF);
    hdr[5]  = (BYTE)((riff_sz >> 8)  & 0xFF);
    hdr[6]  = (BYTE)((riff_sz >> 16) & 0xFF);
    hdr[7]  = (BYTE)((riff_sz >> 24) & 0xFF);
    hdr[40] = (BYTE)(data_sz & 0xFF);
    hdr[41] = (BYTE)((data_sz >> 8)  & 0xFF);
    hdr[42] = (BYTE)((data_sz >> 16) & 0xFF);
    hdr[43] = (BYTE)((data_sz >> 24) & 0xFF);
    DWORD wrote = 0;
    WriteFile(h, hdr, 44, &wrote, NULL);
    WriteFile(h, out, (DWORD)(n_out * 2), &wrote, NULL);
    CloseHandle(h);
    free(out);
}

/* Synth one fragment's text via the 32-bit spfy_synth.exe subprocess, then
 * stream its WAV (with volume gain + boundary events) to the SAPI site. */
static HRESULT speak_one_frag_text64(SpfyEngine64 *impl,
                                     const SPVTEXTFRAG *f,
                                     ISpTTSEngineSite *site,
                                     float volume_gain,
                                     float selection_st,
                                     float psola_st,
                                     float rate_factor,
                                     uint64_t *cum_samples)
{
    if ((!f->pTextStart || f->ulTextLen == 0)
        && (f->State.eAction != SPVA_Pronounce
            || f->State.pPhoneIds == NULL)) return S_OK;

    WCHAR *w = (WCHAR *)malloc((size_t)(f->ulTextLen + 1) * sizeof(WCHAR));
    if (!w) return E_OUTOFMEMORY;
    if (f->ulTextLen > 0 && f->pTextStart)
        memcpy(w, f->pTextStart, f->ulTextLen * sizeof(WCHAR));
    w[f->ulTextLen] = 0;

    /* For <phoneme> tags, build SPR `\![...]` from pPhoneIds; otherwise
     * convert the verbatim UTF-16 frag text to UTF-8. */
    char *u8 = NULL;
    int   u8n = 0;
    if (f->State.eAction == SPVA_Pronounce && f->State.pPhoneIds) {
        char spr[1024];
        size_t spr_n = sapi_phones_to_spr(f->State.pPhoneIds,
                                          spr, sizeof spr);
        if (spr_n == 0) { free(w); return S_OK; }
        u8n = (int)spr_n + 3;
        u8 = (char *)malloc((size_t)u8n + 1);
        if (!u8) { free(w); return E_OUTOFMEMORY; }
        _snprintf(u8, (size_t)u8n + 1, "\\![%s]", spr);
    } else {
        u8n = WideCharToMultiByte(CP_UTF8, 0, w, (int)f->ulTextLen,
                                  NULL, 0, NULL, NULL);
        if (u8n <= 0) { free(w); return S_OK; }
        u8 = (char *)malloc((size_t)u8n + 1);
        if (!u8) { free(w); return E_OUTOFMEMORY; }
        WideCharToMultiByte(CP_UTF8, 0, w, (int)f->ulTextLen, u8, u8n,
                            NULL, NULL);
        u8[u8n] = 0;
    }

    ULONG word_n = 0, sent_n = 0;
    ULONG *sent_starts = NULL;
    word_pos_t *words = scan_words(w, (int)f->ulTextLen,
                                    &word_n, &sent_starts, &sent_n);
    free(sent_starts);

    WCHAR temp_dir[MAX_PATH];
    GetTempPathW(MAX_PATH, temp_dir);
    WCHAR wav_path[MAX_PATH], evt_path[MAX_PATH];
    _snwprintf(wav_path, MAX_PATH, L"%ls\\spfy_sapi64_%lu_%llu.wav",
               temp_dir, GetCurrentProcessId(),
               (unsigned long long)*cum_samples);
    _snwprintf(evt_path, MAX_PATH, L"%ls\\spfy_sapi64_%lu_%llu.tsv",
               temp_dir, GetCurrentProcessId(),
               (unsigned long long)*cum_samples);

    WCHAR exe[MAX_PATH];
    HRESULT hr = E_FAIL;
    if (locate_synth_exe(exe, MAX_PATH)) {
        int rc = run_synth_subprocess(exe, impl,
                                      u8, wav_path, evt_path,
                                      selection_st);
        if (rc == 0) {
            /* If PSOLA residual is non-zero, pitch-shift the rendered WAV
             * in place before streaming to the site. */
            if (psola_st != 0.0f) {
                psola_shift_wav_inplace(wav_path, psola_st);
            }
            /* If rate_factor != 1, WSOLA time-stretch the WAV next. */
            if (rate_factor != 1.0f) {
                rate_stretch_wav_inplace(wav_path, rate_factor);
            }
            hr = stream_wav_with_events(site, wav_path, evt_path,
                                        words, word_n,
                                        *cum_samples,
                                        f->ulTextSrcOffset,
                                        volume_gain,
                                        rate_factor,
                                        cum_samples);
        }
    }
    DeleteFileW(wav_path);
    DeleteFileW(evt_path);
    free(words);
    free(u8); free(w);
    return hr;
}

/* Synth a run of `n` fragments (sapi_frag_merge.h) in one spfy_synth.exe
 * call. Volume travels inline as \!vp, so streaming applies only the host's
 * base volume; word offsets are absolute, so the text base is 0. */
static HRESULT speak_run_text64(SpfyEngine64 *impl, const SPVTEXTFRAG *f,
                                int n, ISpTTSEngineSite *site,
                                float base_gain, float selection_st,
                                float psola_st, float rate_factor,
                                uint64_t *cum_samples, FILE *dbg)
{
    sapi_merged_t m;
    if (!sapi_merge_frags(f, n, &m)) return E_OUTOFMEMORY;

    ULONG word_n = 0, sent_n = 0;
    ULONG *sent_starts = NULL;
    word_pos_t *words = scan_words(m.wtext, m.wlen, &word_n,
                                    &sent_starts, &sent_n);
    free(sent_starts);
    if (words)
        for (ULONG i = 0; i < word_n; ++i)
            words[i].offset = sapi_merged_src_offset(&m, words[i].offset);

    WCHAR temp_dir[MAX_PATH];
    GetTempPathW(MAX_PATH, temp_dir);
    WCHAR wav_path[MAX_PATH], evt_path[MAX_PATH];
    _snwprintf(wav_path, MAX_PATH, L"%ls\\spfy_sapi64_%lu_%llu.wav",
               temp_dir, GetCurrentProcessId(),
               (unsigned long long)*cum_samples);
    _snwprintf(evt_path, MAX_PATH, L"%ls\\spfy_sapi64_%lu_%llu.tsv",
               temp_dir, GetCurrentProcessId(),
               (unsigned long long)*cum_samples);

    WCHAR exe[MAX_PATH];
    HRESULT hr = E_FAIL;
    int rc = -1;
    if (words && locate_synth_exe(exe, MAX_PATH)) {
        rc = run_synth_subprocess(exe, impl, m.u8,
                                  wav_path, evt_path, selection_st);
        if (rc == 0) {
            if (psola_st != 0.0f) psola_shift_wav_inplace(wav_path, psola_st);
            if (rate_factor != 1.0f) rate_stretch_wav_inplace(wav_path, rate_factor);
            hr = stream_wav_with_events(site, wav_path, evt_path,
                                        words, word_n, *cum_samples, 0,
                                        base_gain, rate_factor, cum_samples);
        }
    }
    if (dbg) {
        fprintf(dbg, "[run of %d frags] text=\"%s\" rc=%d\n", n, m.u8, rc);
        fflush(dbg);
    }
    DeleteFileW(wav_path);
    DeleteFileW(evt_path);
    free(words);
    sapi_merged_free(&m);
    return hr;
}

static HRESULT STDMETHODCALLTYPE
tts_Speak(ISpTTSEngine *This, DWORD dwSpeakFlags, REFGUID rguidFormatId,
          const WAVEFORMATEX *pWaveFormatEx,
          const SPVTEXTFRAG *pTextFragList,
          ISpTTSEngineSite *pOutputSite)
{
    (void)dwSpeakFlags; (void)rguidFormatId; (void)pWaveFormatEx;
    SpfyEngine64 *impl = IMPL_FROM_TTS(This);
    if (!pTextFragList || !pOutputSite) return E_POINTER;
    if (!impl->voice_resolved) return SPERR_UNINITIALIZED;

    const ULONG sr = impl->s2m16 ? 16000u : 8000u;
    uint64_t cum_samples = 0;
    HRESULT hr = S_OK;
    int abort_flag = 0;

    /* See spfy_sapi.c::tts_Speak for the rationale - host rate sliders call
     * ISpVoice::SetRate which surfaces here only via
     * ISpTTSEngineSite::GetRate (NOT in SPVSTATE.RateAdj). */
    long site_base_rate = 0;
    ISpTTSEngineSite_GetRate(pOutputSite, &site_base_rate);

    /* Same story for ISpVoice::SetVolume, and measured the same way: without
     * this call the host volume slider does nothing at all. See
     * spfy_sapi.c::tts_Speak. */
    USHORT site_base_vol = 100;
    if (FAILED(ISpTTSEngineSite_GetVolume(pOutputSite, &site_base_vol)))
        site_base_vol = 100;
    if (site_base_vol > 100) site_base_vol = 100;

    /* SPFY_SAPI_DEBUG diagnostic - see spfy_sapi.c::tts_Speak for the full
     * description. */
    FILE *dbg = NULL;
    if (getenv("SPFY_SAPI_DEBUG")) {
        dbg = spfy_sapi_debug_fopen("_sapi_dbg.log");
        if (dbg) {
            ULONGLONG interest = 0;
            HRESULT ihr = pOutputSite->lpVtbl->GetEventInterest(
                pOutputSite, &interest);
            fprintf(dbg, "\n=== tts_Speak (64-bit) entry pid=%lu ===\n",
                    (unsigned long)GetCurrentProcessId());
            fprintf(dbg, "GetEventInterest: hr=0x%08lX mask=0x%016llX\n",
                    (unsigned long)ihr,
                    (unsigned long long)interest);
            static const struct { int bit; const char *name; } NAMES[] = {
                { 1, "START_INPUT_STREAM" }, { 2, "END_INPUT_STREAM" },
                { 3, "VOICE_CHANGE" },       { 4, "TTS_BOOKMARK" },
                { 5, "WORD_BOUNDARY" },      { 6, "PHONEME" },
                { 7, "SENTENCE_BOUNDARY" },  { 8, "VISEME" },
                { 9, "TTS_AUDIO_LEVEL" },
            };
            for (size_t i = 0; i < sizeof NAMES / sizeof NAMES[0]; ++i) {
                if (interest & (1ULL << NAMES[i].bit))
                    fprintf(dbg, "  + SPEI_%s\n", NAMES[i].name);
            }
            fprintf(dbg, "dwSpeakFlags=0x%08lX\n", (unsigned long)dwSpeakFlags);
            int fi = 0;
            for (const SPVTEXTFRAG *f = pTextFragList; f && fi < 32;
                 f = f->pNext, ++fi) {
                fprintf(dbg, "frag[%d] eAction=%d ulTextLen=%lu "
                            "ulTextSrcOffset=%lu Volume=%lu "
                            "SilenceMSecs=%ld pPhoneIds=%s",
                        fi, (int)f->State.eAction,
                        (unsigned long)f->ulTextLen,
                        (unsigned long)f->ulTextSrcOffset,
                        (unsigned long)f->State.Volume,
                        (long)f->State.SilenceMSecs,
                        f->State.pPhoneIds ? "yes" : "no");
                if (f->pTextStart && f->ulTextLen > 0) {
                    char u8[256];
                    int u8n = WideCharToMultiByte(CP_UTF8, 0,
                        f->pTextStart, (int)f->ulTextLen,
                        u8, (int)(sizeof u8 - 1), NULL, NULL);
                    if (u8n > 0) { u8[u8n] = 0; fprintf(dbg, " text=\"%s\"", u8); }
                }
                fprintf(dbg, "\n");
            }
            fflush(dbg);
        }
    }

    /* Per-fragment iteration mirroring the 32-bit DLL - see
     * spfy_sapi.c::tts_Speak for the rationale. Runs of mergeable fragments
     * are one synth call (sapi_frag_merge.h). */
    /* Not getenv(): the static CRT's copy predates anything the host set
     * after starting, which is when a SAPI host sets it. */
    int merge = GetEnvironmentVariableA("SPFY_SAPI_NO_MERGE", NULL, 0) == 0;
    int frag_idx = 0;
    for (const SPVTEXTFRAG *f = pTextFragList; f && !abort_flag;
         f = f->pNext, ++frag_idx) {
        if (dbg) {
            DWORD a0 = ISpTTSEngineSite_GetActions(pOutputSite);
            fprintf(dbg, "[frag %d start] cum_samples=%llu acts=0x%lX\n",
                    frag_idx, (unsigned long long)cum_samples,
                    (unsigned long)a0);
            fflush(dbg);
        }
        DWORD acts = ISpTTSEngineSite_GetActions(pOutputSite);
        if (acts & SPVES_ABORT) { abort_flag = 1; break; }

        ULONG vol = f->State.Volume;
        if (vol > 100u) vol = 100u;
        float gain = (float)vol / 100.0f * (float)site_base_vol / 100.0f;

        /* Pitch split - see spfy_synth_split_pitch in
         * spfy/src/synth/spfy_synth_lib.c. */
        float target_st = (float)f->State.PitchAdj.MiddleAdj;
        float sel_st = target_st;
        if (sel_st >  1.5f) sel_st =  1.5f;
        if (sel_st < -2.0f) sel_st = -2.0f;
        float psola_st = target_st - sel_st;

        long ra = f->State.RateAdj + site_base_rate;
        if (ra > 10) ra = 10;
        if (ra < -10) ra = -10;
        /* 3^(ra/10), as spfy_sapi.c: the vendor SAPI5Speechify.dll curve. */
        float rate_factor = (float)pow(3.0, (double)ra / 10.0);

        if (f->State.SilenceMSecs > 0) {
            HRESULT shr = emit_silence64(pOutputSite,
                (ULONG)(((uint64_t)f->State.SilenceMSecs * sr) / 1000u),
                &cum_samples);
            if (FAILED(shr)) { hr = shr; break; }
        }

        switch (f->State.eAction) {
        case SPVA_Speak:
        case SPVA_Pronounce:
        case SPVA_SpellOut: {
            /* See spfy_sapi.c::tts_Speak for rationale: a synthetic
             * SPEI_WORD_BOUNDARY at the start of an empty-text Pronounce
             * frag keeps consumers like Balabolka engaged through the
             * subsequent phoneme audio. */
            if (f->State.eAction == SPVA_Pronounce
                && (f->ulTextLen == 0 || !f->pTextStart)) {
                SPEVENT wev = {0};
                wev.eEventId             = SPEI_WORD_BOUNDARY;
                wev.elParamType          = SPET_LPARAM_IS_UNDEFINED;
                wev.ullAudioStreamOffset = cum_samples * 2u;
                wev.wParam = 0;
                wev.lParam = (LPARAM)f->ulTextSrcOffset;
                pOutputSite->lpVtbl->AddEvents(pOutputSite, &wev, 1);
            }
            int run = sapi_frag_run_length(f, merge);
            HRESULT fhr;
            if (run > 1) {
                fhr = speak_run_text64(impl, f, run, pOutputSite,
                                       (float)site_base_vol / 100.0f,
                                       sel_st, psola_st, rate_factor,
                                       &cum_samples, dbg);
                for (int k = 1; k < run; ++k) f = f->pNext;
                frag_idx += run - 1;
            } else {
                fhr = speak_one_frag_text64(impl, f, pOutputSite,
                                            gain, sel_st, psola_st,
                                            rate_factor,
                                            &cum_samples);
            }
            if (FAILED(fhr)) hr = fhr;
            break;
        }
        case SPVA_Silence:
            emit_silence64(pOutputSite,
                (ULONG)(((uint64_t)f->State.SilenceMSecs * sr) / 1000u),
                &cum_samples);
            break;
        case SPVA_Bookmark:
            emit_bookmark64(pOutputSite, cum_samples, f);
            break;
        case SPVA_Section:
        case SPVA_ParseUnknownTag:
        default:
            break;
        }
    }
    /* See spfy_sapi.c::tts_Speak - don't propagate per-frag failure if any
     * audio was written, otherwise consumers (Balabolka) drop the entire
     * playback queue. */
    if (FAILED(hr) && cum_samples > 0 && !abort_flag) {
        hr = S_OK;
    }
    if (dbg) {
        fprintf(dbg,
                "[tts_Speak (64-bit) return] hr=0x%08lX cum_samples=%llu "
                "abort=%d acts=0x%lX\n",
                (unsigned long)hr,
                (unsigned long long)cum_samples, abort_flag,
                (unsigned long)ISpTTSEngineSite_GetActions(pOutputSite));
        fclose(dbg);
    }
    return hr;
}

static HRESULT STDMETHODCALLTYPE
tts_GetOutputFormat(ISpTTSEngine *This,
                    const GUID *pTargetFormatId,
                    const WAVEFORMATEX *pTargetWaveFormatEx,
                    GUID *pDesiredFormatId,
                    WAVEFORMATEX **ppCoMemDesiredWaveFormatEx)
{
    (void)pTargetFormatId; (void)pTargetWaveFormatEx;
    if (!pDesiredFormatId || !ppCoMemDesiredWaveFormatEx) return E_POINTER;
    const DWORD sr = IMPL_FROM_TTS(This)->s2m16 ? 16000u : 8000u;
    WAVEFORMATEX *wfx = (WAVEFORMATEX *)CoTaskMemAlloc(sizeof(WAVEFORMATEX));
    if (!wfx) return E_OUTOFMEMORY;
    wfx->wFormatTag      = WAVE_FORMAT_PCM;
    wfx->nChannels       = 1;
    wfx->nSamplesPerSec  = sr;
    wfx->wBitsPerSample  = 16;
    wfx->nBlockAlign     = 2;
    wfx->nAvgBytesPerSec = sr * 2u;
    wfx->cbSize          = 0;
    *pDesiredFormatId        = SPFY_SPDFID_WaveFormatEx;
    *ppCoMemDesiredWaveFormatEx = wfx;
    return S_OK;
}

static const ISpTTSEngineVtbl g_tts_vtbl = {
    tts_QueryInterface, tts_AddRef, tts_Release,
    tts_Speak, tts_GetOutputFormat,
};


static HRESULT STDMETHODCALLTYPE
tok_QueryInterface(ISpObjectWithToken *This, REFIID riid, void **ppv)
{ return impl_query(IMPL_FROM_TOKEN(This), riid, ppv); }
static ULONG STDMETHODCALLTYPE tok_AddRef(ISpObjectWithToken *This)
{ return impl_addref(IMPL_FROM_TOKEN(This)); }
static ULONG STDMETHODCALLTYPE tok_Release(ISpObjectWithToken *This)
{ return impl_release(IMPL_FROM_TOKEN(This)); }

static HRESULT STDMETHODCALLTYPE
tok_SetObjectToken(ISpObjectWithToken *This, ISpObjectToken *pToken)
{
    SpfyEngine64 *impl = IMPL_FROM_TOKEN(This);
    if (!pToken) return E_INVALIDARG;
    if (impl->pToken) ISpObjectToken_Release(impl->pToken);
    ISpObjectToken_AddRef(pToken);
    impl->pToken = pToken;
    if (!read_voice_name_w(pToken, impl->voice_name,
                           sizeof impl->voice_name / sizeof(WCHAR)))
        return E_FAIL;
    sapi_read_voice_lang(pToken, impl->voice_lang,
                         sizeof impl->voice_lang / sizeof(WCHAR));
    impl->s2m = impl->s2m16 = 0;
    {
        WCHAR vdir[MAX_PATH] = {0}, p[MAX_PATH] = {0}, m[8] = {0};
        DWORD mn = GetEnvironmentVariableW(L"SPFY_2_MODE", m, 8);
        if (voice_dir_w(impl->voice_name, impl->voice_lang, vdir, MAX_PATH)) {
            _snwprintf(p, MAX_PATH - 1, L"%ls\\.s2m-enable", vdir);
            DWORD a = GetFileAttributesW(p);
            int on = mn > 0 && mn < 8 && m[0] != L'0';
            int off = mn > 0 && mn < 8 && m[0] == L'0';
            impl->s2m = !off && (on || (a != INVALID_FILE_ATTRIBUTES
                                        && !(a & FILE_ATTRIBUTE_DIRECTORY)));
            _snwprintf(p, MAX_PATH - 1, L"%ls\\%ls16.vdb", vdir,
                       impl->voice_name);
            impl->s2m16 = impl->s2m
                          && GetFileAttributesW(p) != INVALID_FILE_ATTRIBUTES;
        }
    }
    impl->voice_resolved = 1;
    return S_OK;
}
static HRESULT STDMETHODCALLTYPE
tok_GetObjectToken(ISpObjectWithToken *This, ISpObjectToken **ppToken)
{
    SpfyEngine64 *impl = IMPL_FROM_TOKEN(This);
    if (!ppToken) return E_POINTER;
    *ppToken = impl->pToken;
    if (impl->pToken) ISpObjectToken_AddRef(impl->pToken);
    return S_OK;
}

static const ISpObjectWithTokenVtbl g_tok_vtbl = {
    tok_QueryInterface, tok_AddRef, tok_Release,
    tok_SetObjectToken, tok_GetObjectToken,
};


typedef struct { IClassFactory iface; LONG refcount; } SpfyFactory64;

static HRESULT STDMETHODCALLTYPE
factory_QueryInterface(IClassFactory *This, REFIID riid, void **ppv)
{
    if (!ppv) return E_POINTER;
    *ppv = NULL;
    if (IsEqualIID(riid, &IID_IUnknown)
        || IsEqualIID(riid, &IID_IClassFactory)) {
        *ppv = This;
        InterlockedIncrement(&((SpfyFactory64 *)This)->refcount);
        return S_OK;
    }
    return E_NOINTERFACE;
}
static ULONG STDMETHODCALLTYPE factory_AddRef(IClassFactory *This)
{ return (ULONG)InterlockedIncrement(&((SpfyFactory64 *)This)->refcount); }
static ULONG STDMETHODCALLTYPE factory_Release(IClassFactory *This)
{ return (ULONG)InterlockedDecrement(&((SpfyFactory64 *)This)->refcount); }

static HRESULT STDMETHODCALLTYPE
factory_CreateInstance(IClassFactory *This, IUnknown *pUnkOuter,
                       REFIID riid, void **ppv)
{
    (void)This;
    if (pUnkOuter) return CLASS_E_NOAGGREGATION;
    if (!ppv) return E_POINTER;
    *ppv = NULL;
    SpfyEngine64 *impl = (SpfyEngine64 *)calloc(1, sizeof *impl);
    if (!impl) return E_OUTOFMEMORY;
    impl->tts_iface.lpVtbl   = (CONST_VTBL ISpTTSEngineVtbl       *)&g_tts_vtbl;
    impl->token_iface.lpVtbl = (CONST_VTBL ISpObjectWithTokenVtbl *)&g_tok_vtbl;
    impl->refcount = 1;
    InterlockedIncrement(&g_dll_refs);
    HRESULT hr = impl_query(impl, riid, ppv);
    impl_release(impl);
    return hr;
}
static HRESULT STDMETHODCALLTYPE
factory_LockServer(IClassFactory *This, BOOL fLock)
{
    (void)This;
    if (fLock) InterlockedIncrement(&g_dll_refs);
    else       InterlockedDecrement(&g_dll_refs);
    return S_OK;
}

static const IClassFactoryVtbl g_factory_vtbl = {
    factory_QueryInterface, factory_AddRef, factory_Release,
    factory_CreateInstance, factory_LockServer,
};
static SpfyFactory64 g_factory = {
    { (CONST_VTBL IClassFactoryVtbl *)&g_factory_vtbl }, 1
};

BOOL WINAPI DllMain(HINSTANCE hInst, DWORD reason, LPVOID rsrv);
BOOL WINAPI DllMain(HINSTANCE hInst, DWORD reason, LPVOID rsrv)
{
    (void)rsrv;
    if (reason == DLL_PROCESS_ATTACH) {
        g_hModule = hInst;
        DisableThreadLibraryCalls(hInst);
    }
    return TRUE;
}

HRESULT WINAPI DllGetClassObject(REFCLSID rclsid, REFIID riid, LPVOID *ppv)
{
    if (!ppv) return E_POINTER;
    *ppv = NULL;
    if (!IsEqualCLSID(rclsid, &CLSID_SpfyTTSEngine))
        return CLASS_E_CLASSNOTAVAILABLE;
    return g_factory.iface.lpVtbl->QueryInterface(
        (IClassFactory *)&g_factory, riid, ppv);
}

HRESULT WINAPI DllCanUnloadNow(void)
{
    return g_dll_refs == 0 ? S_OK : S_FALSE;
}

/* Registration is owned by the 32-bit DLL - but we still need
 * DllRegisterServer / DllUnregisterServer for regsvr32 to succeed. */
HRESULT WINAPI DllRegisterServer(void) { return S_OK; }
HRESULT WINAPI DllUnregisterServer(void) { return S_OK; }
