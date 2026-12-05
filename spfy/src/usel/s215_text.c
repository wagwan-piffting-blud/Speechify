#include "s215.h"
#include "s215_par.h"

#include "../../include/spfy/spfy.h"

#include <ctype.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>

/* The front end's tagged output -> what the 2.1.5 selector knows about the
 * text. Two separate scans, as in the Python they come from
 * (reveng/s215/tom_decode.py fe_struct, fe_breaks.py breaks), because the two
 * tokenise slightly differently and the selector was trained on both as
 * they are. */

typedef struct { int32_t *v; size_t n, cap; } ivec_t;

static int ipush(ivec_t *a, int32_t x)
{
    if (a->n == a->cap) {
        size_t cap = a->cap ? a->cap * 2u : 256u;
        int32_t *v = (int32_t *)realloc(a->v, cap * sizeof *v);
        if (!v) return SPFY_E_NOMEM;
        a->v = v;
        a->cap = cap;
    }
    a->v[a->n++] = x;
    return SPFY_OK;
}

static int32_t label_id(const spfy_s215_t *m, const char *s, size_t n)
{
    const char *p = m->labels, *end = m->labels + m->labels_len;
    for (int32_t id = 0; p < end; ++id) {
        size_t len = strlen(p);
        if (len && len == n && memcmp(p, s, n) == 0) return id;
        p += len + 1u;
    }
    return -1;
}

static int has(const char *s, size_t n, const char *needle)
{
    size_t k = strlen(needle);
    for (size_t i = 0; i + k <= n; ++i)
        if (memcmp(s + i, needle, k) == 0) return 1;
    return 0;
}

/* The part of a "<...>" token between its first '[' and its last ']'. A word
 * the front end escapes has a bracketed name of its own (`<![1lu.0i.2vIl]
 * (?d,15) noun,2 [.1,H* l(p100) ...] >`, an SPR word); the body starts after
 * it. Reading from the name's '[' lost the word's first syllable marker, for
 * SPR words and for the words the front end escapes in plain text ("hmm",
 * "and/or"); SPFY_SPR_LEGACY=1 reads that way again. */
static void word_body(const char *tok, size_t n, const char **body, size_t *len)
{
    static int skip_name = -1;
    if (skip_name < 0) skip_name = getenv("SPFY_SPR_LEGACY") == NULL;
    const char *from = tok;
    if (skip_name && n > 3 && tok[1] == '!' && tok[2] == '[') {
        const char *e = (const char *)memchr(tok + 3, ']', n - 3u);
        if (e) from = e + 1;
    }
    const char *a = (const char *)memchr(from, '[', n - (size_t)(from - tok));
    *body = tok;
    *len = 0;
    if (!a) return;
    size_t start = (size_t)(a - tok) + 1u, stop = n - 1u;
    for (size_t i = n; i-- > 0;)
        if (tok[i] == ']') { stop = i; break; }
    if (stop > start) { *body = tok + start; *len = stop - start; }
}

/* Next whitespace-separated piece of [*p, end). */
static int next_piece(const char **p, const char *end, const char **s, size_t *n)
{
    const char *q = *p;
    while (q < end && isspace((unsigned char)*q)) ++q;
    if (q >= end) return 0;
    *s = q;
    while (q < end && !isspace((unsigned char)*q)) ++q;
    *n = (size_t)(q - *s);
    *p = q;
    return 1;
}

typedef struct {
    ivec_t s_word, s_stress, s_acc, s_tone, s_nph, ph;
    int32_t n_words;
} pending_t;

static void pending_clear(pending_t *w)
{
    w->s_word.n = w->s_stress.n = w->s_acc.n = w->s_tone.n = w->s_nph.n = w->ph.n = 0;
    w->n_words = 0;
}

static int struct_word(const spfy_s215_t *m, const char *tok, size_t n, pending_t *w)
{
    const char *body, *p, *s;
    size_t len, k;
    int rc = SPFY_OK;
    word_body(tok, n, &body, &len);
    p = body;
    size_t syl0 = w->s_word.n;
    while (rc == SPFY_OK && next_piece(&p, body + len, &s, &k)) {
        if (k >= 2 && s[0] == '.' && isdigit((unsigned char)s[1])) {
            rc = ipush(&w->s_word, w->n_words);
            if (rc == SPFY_OK) rc = ipush(&w->s_stress, s[1] - '0');
            if (rc == SPFY_OK) rc = ipush(&w->s_acc, memchr(s + 2, ',', k - 2u) != NULL);
            if (rc == SPFY_OK) rc = ipush(&w->s_tone, memchr(s + 2, ';', k - 2u) != NULL);
            if (rc == SPFY_OK) rc = ipush(&w->s_nph, 0);
        } else if (has(s, k, "(p")) {
            if (w->s_word.n == syl0) {
                rc = ipush(&w->s_word, w->n_words);
                if (rc == SPFY_OK) rc = ipush(&w->s_stress, 0);
                if (rc == SPFY_OK) rc = ipush(&w->s_acc, 0);
                if (rc == SPFY_OK) rc = ipush(&w->s_tone, 0);
                if (rc == SPFY_OK) rc = ipush(&w->s_nph, 0);
            }
            if (rc == SPFY_OK) {
                const char *paren = (const char *)memchr(s, '(', k);
                rc = ipush(&w->ph, label_id(m, s, (size_t)(paren - s)));
                ++w->s_nph.v[w->s_nph.n - 1u];
            }
        }
    }
    if (rc != SPFY_OK) return rc;
    /* syllables that got no sound are dropped; a word with none left does not count */
    size_t keep = syl0;
    for (size_t i = syl0; i < w->s_word.n; ++i) {
        if (!w->s_nph.v[i]) continue;
        w->s_word.v[keep] = w->s_word.v[i];
        w->s_stress.v[keep] = w->s_stress.v[i];
        w->s_acc.v[keep] = w->s_acc.v[i];
        w->s_tone.v[keep] = w->s_tone.v[i];
        w->s_nph.v[keep] = w->s_nph.v[i];
        ++keep;
    }
    w->s_word.n = w->s_stress.n = w->s_acc.n = w->s_tone.n = w->s_nph.n = keep;
    if (keep > syl0) ++w->n_words;
    return SPFY_OK;
}

static int struct_emit(const pending_t *w, int32_t phrase, ivec_t *label, ivec_t *cat, ivec_t *phr, ivec_t *edge)
{
    int32_t total = (int32_t)w->s_word.n, n_words = w->n_words, ph = 0;
    int rc = SPFY_OK;
    for (int32_t si = 0; si < total && rc == SPFY_OK;) {
        int32_t wi = w->s_word.v[si], len = 0;
        while (si + len < total && w->s_word.v[si + len] == wi) ++len;
        int32_t wip = n_words == 1 ? 0 : wi == 0 ? 1 : wi == n_words - 1 ? 3 : 2;
        for (int32_t k = 0; k < len && rc == SPFY_OK; ++k, ++si) {
            int32_t siw = len == 1 ? 0 : k == 0 ? 1 : k == len - 1 ? 3 : 2;
            int32_t sip = total == 1 ? 0 : si == 0 ? 1 : si == total - 1 ? 3 : si == total - 2 ? 4 : 2;
            int32_t stress = w->s_stress.v[si] < 2 ? w->s_stress.v[si] : 2;
            int32_t c = ((siw * 4 + wip) * 5 + sip) * 12 + stress * 2 + w->s_acc.v[si] + 6 * w->s_tone.v[si];
            for (int32_t i = 0; i < w->s_nph.v[si] && rc == SPFY_OK; ++i, ++ph) {
                rc = ipush(label, w->ph.v[ph]);
                if (rc == SPFY_OK) rc = ipush(cat, c);
                if (rc == SPFY_OK) rc = ipush(phr, phrase);
                if (rc == SPFY_OK) rc = ipush(edge, i ? 1 : (k == 0 ? 3 : 2));
            }
        }
    }
    return rc;
}

typedef struct {
    int    open, start_pct, tone, end_pct, end_open;
    double start_pause, end_pause;
    size_t w0, nw;
} bphrase_t;

static int breaks_rows(const char *fe, size_t n, float **out, size_t *out_rows)
{
    bphrase_t *ph = NULL, cur;
    size_t n_ph = 0, cap = 0;
    ivec_t wc = { NULL, 0, 0 };
    int have_cur = 0, pend_pct = 0, rc = SPFY_OK;
    memset(&cur, 0, sizeof cur);
    for (size_t i = 0; i < n && rc == SPFY_OK;) {
        char c = fe[i];
        if (c == '{') {
            char nx = (i + 1u < n && fe[i + 1u] != '\n') ? fe[i + 1u] : '\0';
            if (have_cur) wc.n = cur.w0;
            memset(&cur, 0, sizeof cur);
            cur.open = nx == '.' ? 1 : nx == ',' ? 2 : 3;
            cur.start_pct = pend_pct;
            cur.w0 = wc.n;
            have_cur = 1;
            pend_pct = 0;
            i += (i + 1u < n && fe[i + 1u] != '\n') ? 2u : 1u;
        } else if (c == '}') {
            if (have_cur) {
                if (n_ph == cap) {
                    cap = cap ? cap * 2u : 64u;
                    bphrase_t *q = (bphrase_t *)realloc(ph, cap * sizeof *q);
                    if (!q) { rc = SPFY_E_NOMEM; break; }
                    ph = q;
                }
                ph[n_ph++] = cur;
                have_cur = 0;
            }
            ++i;
        } else if (c == '%') {
            pend_pct = 1;
            if (n_ph) ph[n_ph - 1u].end_pct = 1;
            ++i;
        } else if (c == 'p' && n - i >= 6u && memcmp(fe + i, "pau(p", 5) == 0) {
            size_t j = i + 5u;
            int digits = 0;
            if (j + 1u < n && fe[j] == '?' && fe[j + 1u] == 'd') {
                j += 2u;
            } else {
                while (j < n && isdigit((unsigned char)fe[j])) { ++j; digits = 1; }
                if (!digits) { ++i; continue; }
            }
            if (j >= n || fe[j] != ')') { ++i; continue; }
            if (have_cur && cur.nw == 0 && digits) {
                cur.start_pause = (double)strtol(fe + i + 5u, NULL, 10) / 100.0;
                if (n_ph) ph[n_ph - 1u].end_pause = cur.start_pause;
            }
            i = j + 1u;
        } else if (c == '<') {
            const char *gt = (const char *)memchr(fe + i, '>', n - i);
            if (!gt) { ++i; continue; }
            size_t tn = (size_t)(gt - (fe + i)) + 1u;
            if (have_cur) {
                const char *body, *p, *s;
                size_t len, k;
                int32_t count = 0;
                word_body(fe + i, tn, &body, &len);
                p = body;
                while (next_piece(&p, body + len, &s, &k)) {
                    if (k >= 2 && s[0] == '.' && isdigit((unsigned char)s[1])) {
                        if (has(s, k, ";L-H%")) cur.tone = 2;
                        else if (memchr(s, ';', k) && cur.tone == 0) cur.tone = 1;
                    } else if (has(s, k, "(p")) {
                        ++count;
                    }
                }
                if (count) {
                    rc = ipush(&wc, count);
                    ++cur.nw;
                }
            }
            i += tn;
        } else {
            ++i;
        }
    }
    size_t rows = 0;
    float *b = NULL;
    if (rc == SPFY_OK) {
        for (size_t i = 0; i + 1u < n_ph; ++i) ph[i].end_open = ph[i + 1u].open;
        for (size_t i = 0; i < n_ph; ++i)
            for (size_t w = 0; w < ph[i].nw; ++w) rows += (size_t)wc.v[ph[i].w0 + w];
        b = (float *)malloc((rows ? rows : 1u) * SPFY_S215_NBRK * sizeof *b);
        int32_t *since = (int32_t *)malloc((n_ph ? n_ph : 1u) * sizeof *since);
        int32_t *until = (int32_t *)malloc((n_ph ? n_ph : 1u) * sizeof *until);
        if (!b || !since || !until) {
            rc = SPFY_E_NOMEM;
        } else {
            int32_t k = 0;
            for (size_t i = 0; i < n_ph; ++i) {
                if (ph[i].start_pct) k = 0;
                since[i] = k++;
            }
            k = 0;
            for (size_t i = n_ph; i-- > 0;) {
                if (ph[i].end_pct || i == n_ph - 1u) k = 0;
                until[i] = k++;
            }
            float *r = b;
            for (size_t i = 0; i < n_ph; ++i) {
                int32_t tot = 0, nw = (int32_t)ph[i].nw, w_before = 0, w_after = 0, done = 0;
                for (size_t w = 0; w < ph[i].nw; ++w) tot += wc.v[ph[i].w0 + w];
                for (size_t j = i - (size_t)since[i]; j < i; ++j) w_before += (int32_t)ph[j].nw;
                for (size_t j = i + 1u; j <= i + (size_t)until[i]; ++j) w_after += (int32_t)ph[j].nw;
                for (int32_t wi = 0; wi < nw; ++wi) {
                    for (int32_t q = 0; q < wc.v[ph[i].w0 + (size_t)wi]; ++q, ++done, r += SPFY_S215_NBRK) {
                        r[0] = (float)ph[i].end_pct;
                        r[1] = (float)ph[i].end_open;
                        r[2] = (float)ph[i].end_pause;
                        r[3] = (float)ph[i].tone;
                        r[4] = (float)ph[i].start_pct;
                        r[5] = (float)ph[i].open;
                        r[6] = (float)ph[i].start_pause;
                        r[7] = (float)(tot - 1 - done);
                        r[8] = (float)done;
                        r[9] = (float)(nw - 1 - wi);
                        r[10] = (float)wi;
                        r[11] = (float)nw;
                        r[12] = (float)until[i];
                        r[13] = (float)since[i];
                        r[14] = (float)(w_after + nw - 1 - wi);
                        r[15] = (float)(w_before + wi);
                    }
                }
            }
        }
        free(since);
        free(until);
    }
    free(ph);
    free(wc.v);
    if (rc != SPFY_OK) { free(b); return rc; }
    *out = b;
    *out_rows = rows;
    return SPFY_OK;
}

void spfy_s215_utt_free(spfy_s215_utt_t *u)
{
    if (!u) return;
    free(u->label);  free(u->cat);  free(u->phrase);  free(u->edge);
    free(u->brk);  free(u->tg);  free(u->props);  free(u->propx);
    memset(u, 0, sizeof *u);
}

int spfy_s215_parse_fe(const spfy_s215_t *m, const char *fe, size_t n, spfy_s215_utt_t *u)
{
    if (!m || !fe || !u) return SPFY_E_INVAL;
    memset(u, 0, sizeof *u);
    pending_t w;
    ivec_t label = { NULL, 0, 0 }, cat = { NULL, 0, 0 }, phr = { NULL, 0, 0 }, edge = { NULL, 0, 0 };
    memset(&w, 0, sizeof w);
    int32_t phrase = -1;
    int rc = SPFY_OK;
    for (size_t i = 0; i < n && rc == SPFY_OK;) {
        if (fe[i] == '{') {
            ++phrase;
            pending_clear(&w);
            ++i;
        } else if (fe[i] == '}') {
            rc = struct_emit(&w, phrase, &label, &cat, &phr, &edge);
            pending_clear(&w);
            ++i;
        } else if (fe[i] == '<') {
            const char *gt = (const char *)memchr(fe + i, '>', n - i);
            if (!gt) { ++i; continue; }
            size_t tn = (size_t)(gt - (fe + i)) + 1u;
            rc = struct_word(m, fe + i, tn, &w);
            i += tn;
        } else {
            ++i;
        }
    }
    free(w.s_word.v);  free(w.s_stress.v);  free(w.s_acc.v);  free(w.s_tone.v);  free(w.s_nph.v);  free(w.ph.v);
    size_t rows = 0;
    if (rc == SPFY_OK) rc = breaks_rows(fe, n, &u->brk, &rows);
    if (rc != SPFY_OK) {
        free(label.v);  free(cat.v);  free(phr.v);  free(edge.v);
        spfy_s215_utt_free(u);
        return rc;
    }
    if (rows != label.n) {
        free(u->brk);
        u->brk = NULL;
    }
    u->label = label.v;  u->cat = cat.v;  u->phrase = phr.v;  u->edge = edge.v;
    u->t.n_phones = (uint32_t)label.n;
    u->t.label = u->label;  u->t.cat = u->cat;  u->t.phrase = u->phrase;  u->t.edge = u->edge;
    u->t.brk = u->brk;
    return SPFY_OK;
}

typedef struct {
    const spfy_s215_t *m;
    const float       *propx;
    float             *props;
    size_t             rows;
    int                rc;
} targets_t;

/* one learned target (model k) for every slot */
static void one_target(void *ctx, uint32_t k)
{
    targets_t *c = (targets_t *)ctx;
    const size_t NX = SPFY_S215_NPX, NP = c->m->NPROP;
    double *x = (double *)malloc((c->rows ? c->rows : 1u) * NX * sizeof *x);
    double *o = (double *)malloc((c->rows ? c->rows : 1u) * sizeof *o);
    if (!x || !o) {
        c->rc = SPFY_E_NOMEM;
    } else {
        for (size_t i = 0; i < c->rows * NX; ++i) x[i] = (double)c->propx[i];
        spfy_gbdt_raw_rows(&c->m->prop[k], x, c->rows, o);
        for (size_t r = 0; r < c->rows; ++r) c->props[r * NP + k] = (float)o[r];
    }
    free(x);
    free(o);
}

int spfy_s215_learned_targets(const spfy_s215_t *m, spfy_s215_utt_t *u, const float *tg)
{
    static const int off[6] = { -3, -2, -1, 1, 2, 3 };
    const size_t n = u->t.n_phones, NP = m->NPROP, NX = SPFY_S215_NPX;
    free(u->tg);  free(u->props);  free(u->propx);
    u->tg = u->props = u->propx = NULL;
    u->t.tg = u->t.props = u->t.propx = NULL;
    if (!tg) return SPFY_OK;
    u->tg = (float *)malloc((n ? n : 1u) * 10u * sizeof *u->tg);
    if (!u->tg) return SPFY_E_NOMEM;
    memcpy(u->tg, tg, n * 10u * sizeof *u->tg);
    u->t.tg = u->tg;
    if (!u->brk) return SPFY_OK;
    for (size_t k = 0; k < NP; ++k)
        if (m->prop[k].n_features != NX) return SPFY_E_FORMAT;
    u->propx = (float *)malloc((n ? n : 1u) * 2u * NX * sizeof *u->propx);
    u->props = (float *)malloc((n ? n : 1u) * 2u * NP * sizeof *u->props);
    if (!u->propx || !u->props) return SPFY_E_NOMEM;
    for (size_t p = 0; p < n; ++p) {
        int32_t c = u->cat[p];
        for (size_t h = 0; h < 2u; ++h) {
            float *r = u->propx + (2u * p + h) * NX;
            const float *t = tg + (2u * p + h) * 5u;
            r[0] = (float)u->label[p];
            r[1] = (float)h;
            r[2] = (float)(c % 12);
            r[3] = (float)((c / 12) % 5);
            r[4] = (float)((c / 60) % 4);
            r[5] = (float)(c / 240);
            r[6] = (float)u->edge[p];
            for (int k = 0; k < 6; ++k) {
                long q = (long)p + off[k];
                r[7 + k] = (q >= 0 && (size_t)q < n && u->phrase[q] == u->phrase[p]) ? (float)u->label[q] : -2.0f;
            }
            memcpy(r + 13, u->brk + p * SPFY_S215_NBRK, SPFY_S215_NBRK * sizeof *r);
            for (size_t k = 0; k < 4u; ++k) r[13u + SPFY_S215_NBRK + k] = isnan(t[0]) ? -1.0f : t[k];
        }
    }
    targets_t job = { m, u->propx, u->props, 2u * n, SPFY_OK };
    spfy_s215_parallel((uint32_t)NP, one_target, &job);
    if (job.rc != SPFY_OK) return job.rc;
    if ((m->v2_flags & 2u) && NP >= 3u && n > 0u) {
        const int cv3 = (m->v2_flags & 4u) != 0u;
        const float ca = cv3 ? 0.125f : 0.25f;
        const float cb = cv3 ? 0.75f : 0.5f;
        const float ce_w = cv3 ? 0.875f : 0.75f;
        size_t ns = 2u * n;
        float *orig = (float *)malloc(ns * 3u * sizeof *orig);
        if (!orig) return SPFY_E_NOMEM;
        for (size_t s = 0; s < ns; ++s) {
            orig[s * 3u + 0u] = u->props[s * NP + 0u];
            orig[s * 3u + 1u] = u->props[s * NP + 1u];
            orig[s * 3u + 2u] = u->props[s * NP + 2u];
        }
        for (size_t s = 0; s < ns; ++s) {
            int hp = s > 0u && u->phrase[(s - 1u) / 2u] == u->phrase[s / 2u];
            int hn = (s + 1u < ns) && u->phrase[(s + 1u) / 2u] == u->phrase[s / 2u];
            float b0 = orig[s * 3u + 0u], m0 = orig[s * 3u + 1u], e0 = orig[s * 3u + 2u];
            u->props[s * NP + 0u] = hp ? ((ca * orig[(s - 1u) * 3u + 2u] + cb * b0) + ca * m0) : (ce_w * b0 + ca * m0);
            u->props[s * NP + 1u] = (ca * b0 + cb * m0) + ca * e0;
            u->props[s * NP + 2u] = hn ? ((ca * m0 + cb * e0) + ca * orig[(s + 1u) * 3u + 0u]) : (ca * m0 + ce_w * e0);
        }
        free(orig);
    }
    {
        /* SPFY_S215_F0_GAIN=<g>: experiment, the pitch targets' distance from
         * the voice's usual pitch is multiplied by g (unset: as learned) */
        const char *ge = getenv("SPFY_S215_F0_GAIN");
        float g = (ge && *ge) ? (float)atof(ge) : (m->w_f0Gain > 0.0 ? (float)m->w_f0Gain : 1.0f);
        if (g != 1.0f && NP >= 3u && n > 0u) {
            double sum = 0.0;
            size_t cnt = 0;
            if ((m->v2_flags & 4u) && NP >= 4u) {
                for (size_t s = 0; s < 2u * n; ++s) {
                    float v = u->props[s * NP + 1u];
                    if (u->props[s * NP + 3u] >= 0.5f && v != 0.0f) { sum += (double)v; ++cnt; }
                }
            }
            if (!cnt) {
                for (uint32_t x = 0; x < m->n_units; ++x) {
                    float v = m->uprops[(size_t)x * NP + 1u];
                    if (v != 0.0f) { sum += (double)v; ++cnt; }
                }
            }
            float c = cnt ? (float)(sum / (double)cnt) : 0.0f;
            float gl = (m->v2_flags & 4u) ? (1.0f + 0.5f * (g - 1.0f)) : g;
            for (size_t s = 0; s < 2u * n; ++s) {
                for (uint32_t j = 0; j < 3u; ++j) {
                    float d = u->props[s * NP + j] - c;
                    u->props[s * NP + j] = c + (d >= 0.0f ? g : gl) * d;
                }
            }
        }
    }
    u->t.props = u->props;
    u->t.propx = u->propx;
    return SPFY_OK;
}
