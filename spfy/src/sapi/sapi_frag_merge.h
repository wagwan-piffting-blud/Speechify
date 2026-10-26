/* sapi_frag_merge.h - one synth call for a run of SAPI text fragments.
 *
 * With SPF_IS_XML, SAPI splits the text at every tag that changes voice state
 * and delivers one SPVTEXTFRAG per piece: `<volume level="0">A...</volume>The
 * National Weather Service ...` arrives as "A..." (Volume 0) and "The National
 * Weather Service ..." (Volume 100). Synthesising each fragment on its own made
 * every piece its own sentence -- the second one started over with
 * sentence-initial prosody (2026-10-23: the audible half was sample-identical
 * to the sentence spoken alone). The vendor SAPI5Speechify.dll reads it as one
 * sentence.
 *
 * A run is consecutive Speak / SpellOut fragments with text that share RateAdj
 * and PitchAdj.MiddleAdj (both are applied per synth call: selection pitch and
 * the sink's PSOLA / WSOLA pass) and carry no SilenceMSecs after the first.
 * Its texts are joined with spaces into one synth call and each fragment's
 * Volume becomes an inline `\!vp`, which the synth applies per word. Anything
 * else -- Pronounce with phone ids, Silence, Bookmark, a rate or pitch change
 * -- still ends the run. A run of one fragment takes the old path unchanged.
 * SPFY_SAPI_NO_MERGE=1 restores fragment-by-fragment synthesis.
 *
 * Header-only and static: spfy_sapi.c and spfy_sapi64.c are separate DLLs
 * built by different toolchains (CMake / a bare gcc call in build32.bat). */
#ifndef SAPI_FRAG_MERGE_H
#define SAPI_FRAG_MERGE_H

#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "sapiddk_min.h"

typedef struct {
    WCHAR *wtext;      /* fragment texts joined by spaces: what the word scan reads */
    int    wlen;
    char  *u8;         /* the synth text: the same texts with \!vp escapes */
    ULONG *seg_start;  /* per fragment: where its text starts in wtext */
    ULONG *seg_len;
    ULONG *seg_src;    /* per fragment: ulTextSrcOffset */
    int    n;
} sapi_merged_t;

static int sapi_frag_mergeable(const SPVTEXTFRAG *f)
{
    return (f->State.eAction == SPVA_Speak || f->State.eAction == SPVA_SpellOut)
        && f->pTextStart && f->ulTextLen > 0;
}

static int sapi_frag_run_length(const SPVTEXTFRAG *f, int enabled)
{
    if (!enabled || !sapi_frag_mergeable(f)) return 1;
    int n = 1;
    for (const SPVTEXTFRAG *g = f->pNext;
         g && sapi_frag_mergeable(g)
           && g->State.RateAdj == f->State.RateAdj
           && g->State.PitchAdj.MiddleAdj == f->State.PitchAdj.MiddleAdj
           && g->State.SilenceMSecs <= 0;
         g = g->pNext)
        ++n;
    return n;
}

static void sapi_merged_free(sapi_merged_t *m)
{
    free(m->wtext); free(m->u8);
    free(m->seg_start); free(m->seg_len); free(m->seg_src);
    memset(m, 0, sizeof *m);
}

static int sapi_merge_frags(const SPVTEXTFRAG *f, int n, sapi_merged_t *m)
{
    memset(m, 0, sizeof *m);
    size_t wcap = 0, ucap = 0;
    const SPVTEXTFRAG *g = f;
    for (int i = 0; i < n; ++i, g = g->pNext) {
        wcap += g->ulTextLen + 1;
        ucap += (size_t)g->ulTextLen * 3u + 16u;   /* UTF-8 worst case + " \!vp100 " */
    }
    m->wtext     = (WCHAR *)malloc((wcap + 1) * sizeof(WCHAR));
    m->u8        = (char *)malloc(ucap + 1);
    m->seg_start = (ULONG *)malloc((size_t)n * sizeof(ULONG));
    m->seg_len   = (ULONG *)malloc((size_t)n * sizeof(ULONG));
    m->seg_src   = (ULONG *)malloc((size_t)n * sizeof(ULONG));
    if (!m->wtext || !m->u8 || !m->seg_start || !m->seg_len || !m->seg_src) {
        sapi_merged_free(m);
        return 0;
    }
    int wl = 0;
    size_t ul = 0;
    ULONG prev_vol = 100;
    g = f;
    for (int i = 0; i < n; ++i, g = g->pNext) {
        if (i > 0) {
            m->wtext[wl++] = L' ';
            m->u8[ul++] = ' ';
        }
        ULONG vol = g->State.Volume > 100u ? 100u : g->State.Volume;
        if (vol != prev_vol) {
            ul += (size_t)sprintf(m->u8 + ul, "\\!vp%lu ", (unsigned long)vol);
            prev_vol = vol;
        }
        m->seg_start[i] = (ULONG)wl;
        m->seg_len[i]   = g->ulTextLen;
        m->seg_src[i]   = g->ulTextSrcOffset;
        memcpy(m->wtext + wl, g->pTextStart, g->ulTextLen * sizeof(WCHAR));
        wl += (int)g->ulTextLen;
        int k = WideCharToMultiByte(CP_UTF8, 0, g->pTextStart, (int)g->ulTextLen,
                                    m->u8 + ul, (int)(ucap - ul), NULL, NULL);
        if (k > 0) ul += (size_t)k;
    }
    m->wtext[wl] = 0;
    m->u8[ul] = 0;
    m->wlen = wl;
    m->n = n;
    return 1;
}

/* Source-text offset (what SAPI events report) of position `o` in wtext. The
 * joining spaces belong to no fragment; a word never starts on one. */
static ULONG sapi_merged_src_offset(const sapi_merged_t *m, ULONG o)
{
    for (int i = m->n - 1; i >= 0; --i)
        if (o >= m->seg_start[i])
            return m->seg_src[i] + (o - m->seg_start[i]);
    return o;
}

#endif
