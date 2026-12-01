/* The language folder a SAPI voice lives in (<Documents>\Speechify\<lang>\<name>),
 * shared by spfy_sapi.dll, which writes it into each token as VoiceLang, and both
 * DLLs, which read it back to find the voice's files. */
#ifndef SPFY_SAPI_VOICE_LANG_H
#define SPFY_SAPI_VOICE_LANG_H

#include "sapiddk_min.h"

#include <wchar.h>

/* Same shape test as voice_find.c's looks_like_lang(): two ASCII letters, '-',
 * then two or more ASCII letters or digits ("en-US", "es-MX", "fr-CA"). */
static int sapi_lang_shaped(const WCHAR *s)
{
    size_t i;
    for (i = 0; s[i]; ++i) {
        WCHAR c = s[i];
        int alpha = (c >= L'a' && c <= L'z') || (c >= L'A' && c <= L'Z');
        int digit = c >= L'0' && c <= L'9';
        if (i == 2 ? c != L'-' : i < 2 ? !alpha : !(alpha || digit)) return 0;
    }
    return i >= 5;
}

/* The token's VoiceLang, or "en-US" for tokens registered before it existed
 * (2026-11-22), which were all en-US. */
static void sapi_read_voice_lang(ISpObjectToken *tok, WCHAR *out, size_t out_n)
{
    LPWSTR pw = NULL;
    wcsncpy(out, L"en-US", out_n - 1);
    out[out_n - 1] = 0;
    if (SUCCEEDED(ISpObjectToken_GetStringValue(tok, L"VoiceLang", &pw)) && pw
        && sapi_lang_shaped(pw) && wcslen(pw) < out_n) {
        wcsncpy(out, pw, out_n - 1);
        out[out_n - 1] = 0;
    }
    if (pw) CoTaskMemFree(pw);
}

#endif
