/* sapi_say TOKEN_NAME OUT.wav RATE TEXT -- speak TEXT with the SAPI voice token
 * HKLM\...\Voices\Tokens\TOKEN_NAME into a 16-bit mono WAV at RATE Hz.
 * The output is an in-memory ISpStreamFormat of our own: wine's SpStream has
 * no BindToFile. */
#define COBJMACROS
#define CINTERFACE
#define INITGUID
#include <windows.h>
#include <sapi.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>

DEFINE_GUID(SPDFID_WaveFormatEx_, 0xC31ADBAE, 0x527F, 0x4ff5, 0xA2, 0x30, 0xF6, 0x2B, 0xB6, 0x1F, 0xF7, 0x0C);

typedef struct {
    ISpStreamFormat iface;
    LONG            ref;
    BYTE           *buf;
    size_t          n, cap, pos;
    WAVEFORMATEX    wfx;
} mem_stream;

#define MS(p) ((mem_stream *)(p))

static HRESULT STDMETHODCALLTYPE ms_qi(ISpStreamFormat *This, REFIID riid, void **ppv)
{
    if (IsEqualIID(riid, &IID_IUnknown) || IsEqualIID(riid, &IID_ISequentialStream)
        || IsEqualIID(riid, &IID_IStream) || IsEqualIID(riid, &IID_ISpStreamFormat)) {
        *ppv = This;
        InterlockedIncrement(&MS(This)->ref);
        return S_OK;
    }
    *ppv = NULL;
    return E_NOINTERFACE;
}
static ULONG STDMETHODCALLTYPE ms_addref(ISpStreamFormat *This) { return (ULONG)InterlockedIncrement(&MS(This)->ref); }
static ULONG STDMETHODCALLTYPE ms_release(ISpStreamFormat *This) { return (ULONG)InterlockedDecrement(&MS(This)->ref); }

static HRESULT STDMETHODCALLTYPE ms_read(ISpStreamFormat *This, void *pv, ULONG cb, ULONG *got)
{
    (void)This; (void)pv; (void)cb;
    if (got) *got = 0;
    return S_FALSE;
}
static HRESULT STDMETHODCALLTYPE ms_write(ISpStreamFormat *This, const void *pv, ULONG cb, ULONG *put)
{
    mem_stream *s = MS(This);
    if (s->pos + cb > s->cap) {
        size_t cap = s->cap ? s->cap : 65536;
        while (cap < s->pos + cb) cap *= 2;
        BYTE *nb = realloc(s->buf, cap);
        if (!nb) return E_OUTOFMEMORY;
        s->buf = nb;
        s->cap = cap;
    }
    memcpy(s->buf + s->pos, pv, cb);
    s->pos += cb;
    if (s->pos > s->n) s->n = s->pos;
    if (put) *put = cb;
    return S_OK;
}
static HRESULT STDMETHODCALLTYPE ms_seek(ISpStreamFormat *This, LARGE_INTEGER move, DWORD origin, ULARGE_INTEGER *newpos)
{
    mem_stream *s = MS(This);
    long long base = origin == STREAM_SEEK_SET ? 0 : origin == STREAM_SEEK_CUR ? (long long)s->pos : (long long)s->n;
    long long p = base + move.QuadPart;
    if (p < 0) return STG_E_INVALIDFUNCTION;
    s->pos = (size_t)p;
    if (newpos) newpos->QuadPart = (ULONGLONG)p;
    return S_OK;
}
static HRESULT STDMETHODCALLTYPE ms_setsize(ISpStreamFormat *This, ULARGE_INTEGER sz) { (void)This; (void)sz; return S_OK; }
static HRESULT STDMETHODCALLTYPE ms_copyto(ISpStreamFormat *This, IStream *d, ULARGE_INTEGER cb, ULARGE_INTEGER *r, ULARGE_INTEGER *w)
{ (void)This; (void)d; (void)cb; (void)r; (void)w; return E_NOTIMPL; }
static HRESULT STDMETHODCALLTYPE ms_commit(ISpStreamFormat *This, DWORD f) { (void)This; (void)f; return S_OK; }
static HRESULT STDMETHODCALLTYPE ms_revert(ISpStreamFormat *This) { (void)This; return E_NOTIMPL; }
static HRESULT STDMETHODCALLTYPE ms_lock(ISpStreamFormat *This, ULARGE_INTEGER o, ULARGE_INTEGER cb, DWORD t)
{ (void)This; (void)o; (void)cb; (void)t; return E_NOTIMPL; }
static HRESULT STDMETHODCALLTYPE ms_unlock(ISpStreamFormat *This, ULARGE_INTEGER o, ULARGE_INTEGER cb, DWORD t)
{ (void)This; (void)o; (void)cb; (void)t; return E_NOTIMPL; }
static HRESULT STDMETHODCALLTYPE ms_stat(ISpStreamFormat *This, STATSTG *st, DWORD f)
{
    (void)f;
    memset(st, 0, sizeof *st);
    st->type = STGTY_STREAM;
    st->cbSize.QuadPart = MS(This)->n;
    return S_OK;
}
static HRESULT STDMETHODCALLTYPE ms_clone(ISpStreamFormat *This, IStream **pp) { (void)This; *pp = NULL; return E_NOTIMPL; }
static HRESULT STDMETHODCALLTYPE ms_getformat(ISpStreamFormat *This, GUID *fmt, WAVEFORMATEX **wfx)
{
    *fmt = SPDFID_WaveFormatEx_;
    *wfx = CoTaskMemAlloc(sizeof(WAVEFORMATEX));
    if (!*wfx) return E_OUTOFMEMORY;
    **wfx = MS(This)->wfx;
    return S_OK;
}

static ISpStreamFormatVtbl ms_vtbl = {
    ms_qi, ms_addref, ms_release, ms_read, ms_write, ms_seek, ms_setsize, ms_copyto,
    ms_commit, ms_revert, ms_lock, ms_unlock, ms_stat, ms_clone, ms_getformat,
};

static int fail(const char *what, HRESULT hr)
{
    fprintf(stderr, "%s failed: 0x%08lx\n", what, (unsigned long)hr);
    return 1;
}

static int write_wav(const wchar_t *path, const mem_stream *s)
{
    FILE *fp = _wfopen(path, L"wb");
    if (!fp) return -1;
    DWORD data = (DWORD)s->n, riff = 36 + data, fmt_len = 16;
    fwrite("RIFF", 1, 4, fp); fwrite(&riff, 4, 1, fp); fwrite("WAVEfmt ", 1, 8, fp);
    fwrite(&fmt_len, 4, 1, fp); fwrite(&s->wfx, 16, 1, fp);
    fwrite("data", 1, 4, fp); fwrite(&data, 4, 1, fp); fwrite(s->buf, 1, s->n, fp);
    fclose(fp);
    return 0;
}

int wmain(int argc, wchar_t **argv)
{
    if (argc != 5) {
        fprintf(stderr, "usage: sapi_say TOKEN_NAME OUT.wav RATE TEXT\n");
        return 2;
    }
    WCHAR id[512];
    _snwprintf(id, 511, L"HKEY_LOCAL_MACHINE\\SOFTWARE\\Microsoft\\Speech\\Voices\\Tokens\\%ls", argv[1]);
    id[511] = 0;
    DWORD rate = (DWORD)wcstoul(argv[3], NULL, 10);

    HRESULT hr = CoInitializeEx(NULL, COINIT_APARTMENTTHREADED);
    if (FAILED(hr)) return fail("CoInitializeEx", hr);

    ISpVoice *voice = NULL;
    hr = CoCreateInstance(&CLSID_SpVoice, NULL, CLSCTX_ALL, &IID_ISpVoice, (void **)&voice);
    if (FAILED(hr)) return fail("CoCreateInstance(SpVoice)", hr);

    ISpObjectToken *tok = NULL;
    hr = CoCreateInstance(&CLSID_SpObjectToken, NULL, CLSCTX_ALL, &IID_ISpObjectToken, (void **)&tok);
    if (FAILED(hr)) return fail("CoCreateInstance(SpObjectToken)", hr);
    hr = ISpObjectToken_SetId(tok, NULL, id, FALSE);
    if (FAILED(hr)) return fail("ISpObjectToken_SetId", hr);
    hr = ISpVoice_SetVoice(voice, tok);
    if (FAILED(hr)) return fail("ISpVoice_SetVoice", hr);

    mem_stream ms = {{&ms_vtbl}, 1, NULL, 0, 0, 0, {WAVE_FORMAT_PCM, 1, rate, rate * 2, 2, 16, 0}};
    hr = ISpVoice_SetOutput(voice, (IUnknown *)&ms.iface, TRUE);
    if (FAILED(hr)) return fail("ISpVoice_SetOutput", hr);

    hr = ISpVoice_Speak(voice, argv[4], SPF_DEFAULT, NULL);
    if (FAILED(hr)) return fail("ISpVoice_Speak", hr);

    ISpObjectToken_Release(tok);
    ISpVoice_Release(voice);
    CoUninitialize();
    if (write_wav(argv[2], &ms) != 0) return fail("write_wav", E_FAIL);
    fprintf(stderr, "wrote %u bytes of PCM\n", (unsigned)ms.n);
    free(ms.buf);
    return 0;
}
