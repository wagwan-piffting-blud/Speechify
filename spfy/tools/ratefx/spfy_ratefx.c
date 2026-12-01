/* spfy_ratefx -- Speechify's \!rpN time-scale applied to an arbitrary WAV.
 *
 * Reference implementation for the Audacity Nyquist port (spfy_rate.ny). The
 * walk is SWIttsWsola's time-scaled body (FUN_08ee36e0 / FUN_08ee33f0 /
 * FUN_08ee1640) run over the whole file as ONE span, generalised from the
 * engine's 8/16 kHz geometry to any rate and channel count:
 *
 *     W = 10 ms, hop = W/2, corr = 2W, stride = W/40, crossfade linear over W
 *
 * --engine runs the same input through spfy_wsola_push_engine instead (8 or
 * 16 kHz mono only), which is the control the generalised walk is checked
 * against. */

#include "wsola.h"
#include "wav.h"

#include <spfy/spfy.h>

#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    uint32_t sr;
    uint32_t nch;
    size_t   n;
    float  **ch;
} rfx_audio_t;

/* --analysis: lag search runs on this signal instead of the input mix. */
static const rfx_audio_t *g_analysis;
/* --source-hp: undo a Butterworth-highpass bass deficit in the lag-search
 * mix (spfy_rate_core.lsp rfx-unbass); 0 = off. */
static double g_source_fc;

static void hp_den(double fc, double sr, double a[3], double *cw)
{
    double w = 2.0 * 3.14159265358979323846 * fc / sr, alpha = sin(w) / sqrt(2.0);
    *cw = cos(w);
    a[0] = 1.0 + alpha;
    a[1] = -2.0 * *cw;
    a[2] = 1.0 - alpha;
}

/* Nyquist's mix is float32 (sum, then mult), and snd-biquad runs direct form
 * II on double state with float32 output. */
static void unbass_mix(const rfx_audio_t *a, double fc, double *mix)
{
    double af[3], al[3], cwf, cwl;
    hp_den(fc, (double)a->sr, af, &cwf);
    hp_den(20.0, (double)a->sr, al, &cwl);
    double g = (1.0 + cwl) / (1.0 + cwf), r = 1.0 / al[0];
    double b0 = r * g * af[0], b1 = r * g * af[1], b2 = r * g * af[2];
    double a1 = -r * al[1], a2 = -r * al[2];
    float inv = (float)(1.0 / (double)a->nch);
    double z1 = 0.0, z2 = 0.0;
    for (size_t i = 0; i < a->n; ++i) {
        float s = a->ch[0][i];
        for (uint32_t c = 1; c < a->nch; ++c) s = s + a->ch[c][i];
        if (a->nch > 1) s = s * inv;
        double z0 = (double)s + a1 * z1 + a2 * z2;
        mix[i] = (double)(float)(z0 * b0 + z1 * b1 + z2 * b2);
        z2 = z1;
        z1 = z0;
    }
}

typedef struct {
    size_t start;
    size_t end;
    int    plosive;
} rfx_seg_t;

typedef struct {
    size_t nat;
    double tgt;
    int    plosive;
} rfx_unit_t;

typedef struct {
    size_t W, hop, corr, stride;
    double energy_floor;
} rfx_geom_t;

typedef struct {
    float  **ch;
    uint32_t nch;
    size_t   n, cap;
} rfx_out_t;

static uint32_t rd_u32(const uint8_t *p)
{
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8)
         | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static uint16_t rd_u16(const uint8_t *p)
{
    return (uint16_t)((uint32_t)p[0] | ((uint32_t)p[1] << 8));
}

static void wr_u32(uint8_t *p, uint32_t v)
{
    p[0] = (uint8_t)(v & 0xFFu);
    p[1] = (uint8_t)((v >> 8) & 0xFFu);
    p[2] = (uint8_t)((v >> 16) & 0xFFu);
    p[3] = (uint8_t)((v >> 24) & 0xFFu);
}

static void wr_u16(uint8_t *p, uint16_t v)
{
    p[0] = (uint8_t)(v & 0xFFu);
    p[1] = (uint8_t)((v >> 8) & 0xFFu);
}

static void audio_free(rfx_audio_t *a)
{
    if (!a->ch) return;
    for (uint32_t c = 0; c < a->nch; ++c) free(a->ch[c]);
    free(a->ch);
    a->ch = NULL;
}

/* PCM 8/16/24/32, IEEE float 32/64, plain or WAVE_FORMAT_EXTENSIBLE. */
static int wav_read(const char *path, rfx_audio_t *a)
{
    memset(a, 0, sizeof *a);
    FILE *f = fopen(path, "rb");
    if (!f) { perror(path); return -1; }
    uint8_t hdr[12];
    if (fread(hdr, 1, 12, f) != 12 || memcmp(hdr, "RIFF", 4)
            || memcmp(hdr + 8, "WAVE", 4)) {
        fprintf(stderr, "%s: not a RIFF/WAVE file\n", path);
        fclose(f);
        return -1;
    }
    uint16_t fmt_tag = 0, nch = 0, bits = 0;
    uint32_t sr = 0;
    int have_fmt = 0;
    uint8_t *data = NULL;
    uint32_t data_sz = 0;
    for (;;) {
        uint8_t ck[8];
        if (fread(ck, 1, 8, f) != 8) break;
        uint32_t sz = rd_u32(ck + 4);
        if (!memcmp(ck, "fmt ", 4)) {
            uint8_t fm[40] = {0};
            uint32_t take = sz < sizeof fm ? sz : (uint32_t)sizeof fm;
            if (fread(fm, 1, take, f) != take) break;
            if (sz > take) fseek(f, (long)(sz - take), SEEK_CUR);
            fmt_tag = rd_u16(fm);
            nch     = rd_u16(fm + 2);
            sr      = rd_u32(fm + 4);
            bits    = rd_u16(fm + 14);
            if (fmt_tag == 0xFFFEu && take >= 26) fmt_tag = rd_u16(fm + 24);
            have_fmt = 1;
        } else if (!memcmp(ck, "data", 4)) {
            data = (uint8_t *)malloc(sz ? sz : 1u);
            if (!data) break;
            data_sz = (uint32_t)fread(data, 1, sz, f);
            break;
        } else {
            fseek(f, (long)(sz + (sz & 1u)), SEEK_CUR);
        }
    }
    fclose(f);
    if (!have_fmt || !data || nch == 0 || sr == 0) {
        fprintf(stderr, "%s: missing fmt or data chunk\n", path);
        free(data);
        return -1;
    }
    int is_float = (fmt_tag == 3u);
    if (!is_float && fmt_tag != 1u) {
        fprintf(stderr, "%s: unsupported format tag %u\n", path, (unsigned)fmt_tag);
        free(data);
        return -1;
    }
    uint32_t bps = (uint32_t)bits / 8u;
    if (bps == 0 || (is_float && bps != 4u && bps != 8u) || (!is_float && bps > 4u)) {
        fprintf(stderr, "%s: unsupported sample width %u\n", path, (unsigned)bits);
        free(data);
        return -1;
    }
    size_t frame = (size_t)bps * nch;
    a->sr  = sr;
    a->nch = nch;
    a->n   = data_sz / frame;
    a->ch  = (float **)calloc(nch, sizeof *a->ch);
    if (!a->ch) { free(data); return -1; }
    for (uint32_t c = 0; c < nch; ++c) {
        a->ch[c] = (float *)malloc((a->n ? a->n : 1u) * sizeof(float));
        if (!a->ch[c]) { free(data); audio_free(a); return -1; }
    }
    for (size_t i = 0; i < a->n; ++i) {
        for (uint32_t c = 0; c < nch; ++c) {
            const uint8_t *p = data + i * frame + (size_t)c * bps;
            double v;
            if (is_float && bps == 4u) {
                float fv;
                memcpy(&fv, p, 4);
                v = (double)fv;
            } else if (is_float) {
                memcpy(&v, p, 8);
            } else if (bps == 1u) {
                v = ((double)p[0] - 128.0) / 128.0;
            } else if (bps == 2u) {
                v = (double)(int16_t)rd_u16(p) / 32768.0;
            } else if (bps == 3u) {
                int32_t s = (int32_t)((uint32_t)p[0] << 8 | (uint32_t)p[1] << 16
                                      | (uint32_t)p[2] << 24) >> 8;
                v = (double)s / 8388608.0;
            } else {
                v = (double)(int32_t)rd_u32(p) / 2147483648.0;
            }
            a->ch[c][i] = (float)v;
        }
    }
    free(data);
    return 0;
}

static int wav_write(const char *path, float *const *ch, uint32_t nch,
                     size_t n, uint32_t sr, int pcm16)
{
    FILE *f = fopen(path, "wb");
    if (!f) { perror(path); return -1; }
    uint32_t bps = pcm16 ? 2u : 4u;
    uint32_t data_sz = (uint32_t)(n * nch * bps);
    uint8_t hdr[44] = {0};
    memcpy(hdr, "RIFF", 4);
    wr_u32(hdr + 4, 36u + data_sz);
    memcpy(hdr + 8, "WAVEfmt ", 8);
    wr_u32(hdr + 16, 16u);
    wr_u16(hdr + 20, (uint16_t)(pcm16 ? 1u : 3u));
    wr_u16(hdr + 22, (uint16_t)nch);
    wr_u32(hdr + 24, sr);
    wr_u32(hdr + 28, sr * nch * bps);
    wr_u16(hdr + 32, (uint16_t)(nch * bps));
    wr_u16(hdr + 34, (uint16_t)(bps * 8u));
    memcpy(hdr + 36, "data", 4);
    wr_u32(hdr + 40, data_sz);
    int ok = fwrite(hdr, 1, 44, f) == 44;
    for (size_t i = 0; ok && i < n; ++i) {
        for (uint32_t c = 0; ok && c < nch; ++c) {
            float v = ch[c][i];
            if (pcm16) {
                double d = (double)v * 32768.0;
                if (d > 32767.0) d = 32767.0;
                if (d < -32768.0) d = -32768.0;
                int16_t s = (int16_t)lrint(d);
                uint8_t b[2];
                wr_u16(b, (uint16_t)s);
                ok = fwrite(b, 1, 2, f) == 2;
            } else {
                ok = fwrite(&v, 4, 1, f) == 1;
            }
        }
    }
    if (fclose(f) != 0) ok = 0;
    return ok ? 0 : -1;
}

/* Segment sources. All produce half-open sample ranges in file order. */

static int seg_push(rfx_seg_t **v, size_t *n, size_t *cap,
                    size_t s, size_t e, int plosive)
{
    if (e <= s) return 0;
    if (*n == *cap) {
        size_t nc = *cap ? *cap * 2u : 256u;
        rfx_seg_t *nv = (rfx_seg_t *)realloc(*v, nc * sizeof *nv);
        if (!nv) return -1;
        *v = nv;
        *cap = nc;
    }
    (*v)[*n].start = s;
    (*v)[*n].end = e;
    (*v)[*n].plosive = plosive;
    ++*n;
    return 0;
}

/* .phn  -- spfy_dumpwav --phonemes: "start\tend\tphone\tstress", samples.
 * .plan -- "start end flag", samples, flag 1 = plosive (spfy_rate.ny dump).
 * other -- Audacity label track export: "start_s\tend_s\tlabel". */
static int segs_read(const char *path, uint32_t sr, rfx_seg_t **out, size_t *nout)
{
    FILE *f = fopen(path, "r");
    if (!f) { perror(path); return -1; }
    const char *dot = strrchr(path, '.');
    int kind = 2;
    if (dot && !strcmp(dot, ".phn")) kind = 0;
    if (dot && !strcmp(dot, ".plan")) kind = 1;
    rfx_seg_t *v = NULL;
    size_t n = 0, cap = 0;
    char line[512];
    while (fgets(line, sizeof line, f)) {
        if (line[0] == '#' || line[0] == '\n' || line[0] == '\r') continue;
        size_t s, e;
        int plo;
        if (kind == 0) {
            unsigned long a0, b0;
            char ph[64];
            if (sscanf(line, "%lu %lu %63s", &a0, &b0, ph) != 3) continue;
            s = (size_t)a0;
            e = (size_t)b0;
            plo = spfy_wsola_label_is_plosive(ph);
        } else if (kind == 1) {
            unsigned long a0, b0;
            int fl;
            if (sscanf(line, "%lu %lu %d", &a0, &b0, &fl) != 3) continue;
            s = (size_t)a0;
            e = (size_t)b0;
            plo = fl != 0;
        } else {
            double a0, b0;
            char lab[256] = {0};
            int got = sscanf(line, "%lf %lf %255s", &a0, &b0, lab);
            if (got < 2) continue;
            s = (size_t)llround(a0 * (double)sr);
            e = (size_t)llround(b0 * (double)sr);
            plo = got == 3 && spfy_wsola_label_is_plosive(lab);
        }
        if (seg_push(&v, &n, &cap, s, e, plo) != 0) { fclose(f); free(v); return -1; }
    }
    fclose(f);
    *out = v;
    *nout = n;
    return 0;
}

/* Labels -> unit plan. A phone becomes two halfphone units, as the engine's
 * plan holds them; unlabelled gaps and the tail become plain units. */
static rfx_unit_t *plan_build(const rfx_seg_t *seg, size_t nseg, size_t total,
                              double factor, int halves, size_t quantum,
                              size_t *nunits)
{
    if (quantum < 1u) quantum = 1u;
    size_t cap = nseg * 2u + 8u, n = 0;
    rfx_unit_t *u = (rfx_unit_t *)calloc(cap, sizeof *u);
    if (!u) return NULL;
    size_t pos = 0;
    for (size_t i = 0; i <= nseg; ++i) {
        size_t s = (i < nseg) ? seg[i].start : total;
        size_t e = (i < nseg) ? seg[i].end : total;
        if (s > total) s = total;
        if (e > total) e = total;
        if (s < pos) s = pos;
        if (s > pos) {
            if (n + 3u > cap) {
                cap *= 2u;
                rfx_unit_t *nu = (rfx_unit_t *)realloc(u, cap * sizeof *u);
                if (!nu) { free(u); return NULL; }
                u = nu;
            }
            u[n].nat = s - pos;
            u[n].plosive = 0;
            ++n;
            pos = s;
        }
        if (i == nseg || e <= pos) continue;
        if (n + 3u > cap) {
            cap *= 2u;
            rfx_unit_t *nu = (rfx_unit_t *)realloc(u, cap * sizeof *u);
            if (!nu) { free(u); return NULL; }
            u = nu;
        }
        size_t len = e - pos;
        if (halves && len >= 2u * quantum) {
            u[n].nat = (len / quantum / 2u) * quantum;
            u[n].plosive = seg[i].plosive;
            ++n;
            u[n].nat = len - u[n - 1u].nat;
            u[n].plosive = seg[i].plosive;
            ++n;
        } else {
            u[n].nat = len;
            u[n].plosive = seg[i].plosive;
            ++n;
        }
        pos = e;
    }
    for (size_t i = 0; i < n; ++i) u[i].tgt = (double)u[i].nat * factor;
    *nunits = n;
    return u;
}

static rfx_geom_t geom_for(uint32_t sr)
{
    rfx_geom_t g;
    g.W = (size_t)lround((double)sr * 0.010);
    if (g.W < 4u) g.W = 4u;
    g.hop = g.W / 2u;
    g.corr = g.W * 2u;
    g.stride = g.W / 40u;
    if (g.stride < 1u) g.stride = 1u;
    /* _DAT_08ee92c8 = 250.0f on int16 samples over corr/stride = 80 terms. */
    size_t terms = (g.corr + g.stride - 1u) / g.stride;
    g.energy_floor = 250.0 / (32768.0 * 32768.0) * ((double)terms / 80.0);
    return g;
}

static int out_reserve(rfx_out_t *o, size_t extra)
{
    if (o->n + extra <= o->cap) return 0;
    size_t nc = o->cap ? o->cap : 65536u;
    while (nc < o->n + extra) nc *= 2u;
    for (uint32_t c = 0; c < o->nch; ++c) {
        float *p = (float *)realloc(o->ch[c], nc * sizeof(float));
        if (!p) return -1;
        o->ch[c] = p;
    }
    o->cap = nc;
    return 0;
}

static double at(const float *x, size_t n, size_t i)
{
    return i < n ? (double)x[i] : 0.0;
}

static int emit_copy(rfx_out_t *o, const rfx_audio_t *a, size_t from, size_t len)
{
    if (out_reserve(o, len) != 0) return -1;
    for (uint32_t c = 0; c < a->nch; ++c)
        for (size_t j = 0; j < len; ++j)
            o->ch[c][o->n + j] = (float)at(a->ch[c], a->n, from + j);
    o->n += len;
    return 0;
}

/* FUN_08ee1330, including its one-in/one-out energy update per `stride` step,
 * which is an approximation of the windowed energy that decides lags. */
static double atd(const double *x, size_t n, size_t i)
{
    return i < n ? x[i] : 0.0;
}

/* The mono mix stays double: the Nyquist port never rounds it to float32,
 * and a rounded mix flips near-tied lags on long stereo input. */
static size_t find_lag(const double *mix, size_t n, size_t hist0, size_t head0,
                       const rfx_geom_t *g)
{
    double energy = 0.0, cs = 0.0;
    for (size_t i = 0; i < g->corr; i += g->stride) {
        double h = atd(mix, n, head0 + i);
        energy += h * h;
        cs += atd(mix, n, hist0 + i) * h;
    }
    double best = cs / sqrt(energy < g->energy_floor ? g->energy_floor : energy);
    size_t best_lag = 0, cur = 0;
    for (size_t k = g->stride; k <= g->W; k += g->stride) {
        double leave = atd(mix, n, head0 + cur);
        double enter = atd(mix, n, head0 + cur + g->corr);
        energy = enter * enter + (energy - leave * leave);
        cur += g->stride;
        double c = 0.0;
        for (size_t i = 0; i < g->corr; i += g->stride)
            c += atd(mix, n, head0 + cur + i) * atd(mix, n, hist0 + i);
        double score = c / sqrt(energy < g->energy_floor ? g->energy_floor : energy);
        if (score > best) { best = score; best_lag = k; }
    }
    return best_lag;
}

typedef struct {
    size_t frames, resyncs, passthru_units;
} rfx_stats_t;

/* One span, FUN_08ee3670 prologue + FUN_08ee36e0 plan walk + flush.
 *
 * `sps` != 0 selects the engine's numerics: unit lengths in whole ms, target
 * and scale held as float32, out_end = (int)(sps * acc_ms). Only the control
 * uses it; the default keeps everything in double samples so rates with no
 * integer samples-per-ms behave. */
static int walk(const rfx_audio_t *a, const rfx_unit_t *u, size_t nu,
                const rfx_geom_t *g, uint32_t sps, double factor,
                rfx_out_t *o, rfx_stats_t *st)
{
    const size_t W = g->W, hop = g->hop;
    const size_t n = a->n;
    double *mix = (double *)malloc((n ? n : 1u) * sizeof(double));
    double *win_in = (double *)malloc(W * sizeof(double));
    double *win_out = (double *)malloc(W * sizeof(double));
    if (!mix || !win_in || !win_out) { free(mix); free(win_in); free(win_out); return -1; }
    if (g_source_fc > 0.0 && !g_analysis) {
        unbass_mix(a, g_source_fc, mix);
    } else {
        const rfx_audio_t *src = g_analysis ? g_analysis : a;
        double inv = 1.0 / (double)src->nch;
        for (size_t i = 0; i < n; ++i) {
            double s = 0.0;
            for (uint32_t c = 0; c < src->nch; ++c)
                s += i < src->n ? (double)src->ch[c][i] : 0.0;
            mix[i] = s * inv;
        }
    }
    {
        double step = 1.0 / (double)W, rising = 0.0, falling = 1.0;
        for (size_t i = 0; i < W; ++i) {
            win_in[i] = rising;
            win_out[i] = falling;
            rising += step;
            falling -= step;
        }
    }

    int rc = 0;
    if (emit_copy(o, a, 0, hop) != 0) { rc = -1; goto out; }
    size_t rp = hop;
    size_t stop = n > hop ? n - hop : 0u;
    if (stop > rp && nu > 0) {
        size_t ui = 0, in_base = 0, next_base = u[0].nat;
        size_t out_pos = hop, out_base = 0, out_end = 0;
        double acc = 0.0, scale = 1.0;
        float acc_f = 0.0f, scale_f = 1.0f;
#define RFX_STEP(idx, neff)                                                    \
        do {                                                                   \
            if (sps) {                                                         \
                int32_t nm_ = (int32_t)((neff) / sps);                         \
                if (nm_ == 0) nm_ = 1;                                         \
                float t_ = (float)((double)(int32_t)(u[idx].nat / sps)         \
                                   * factor);                                  \
                if ((int32_t)t_ >= nm_ && u[idx].plosive) {                    \
                    scale_f = 1.0f; acc_f += (float)nm_;                       \
                    st->passthru_units++;                                      \
                } else {                                                       \
                    scale_f = t_ > 0.0f ? (float)nm_ / t_ : 1.0f;              \
                    acc_f += t_;                                               \
                }                                                              \
                out_end = (size_t)((float)sps * acc_f);                        \
            } else {                                                           \
                double t_ = u[idx].tgt;                                        \
                if ((long)t_ >= (long)(neff) && u[idx].plosive) {              \
                    scale = 1.0; acc += (double)(neff);                        \
                    st->passthru_units++;                                      \
                } else {                                                       \
                    scale = t_ > 0.0 ? (double)(neff) / t_ : 1.0; acc += t_;  \
                }                                                              \
                out_end = (size_t)acc;                                         \
            }                                                                  \
        } while (0)
        RFX_STEP(0, u[0].nat);
        for (;;) {
            while (out_end <= out_pos + W) {
                if (++ui >= nu) goto done;
                out_base = out_end;
                in_base = next_base;
                next_base += u[ui].nat;
                RFX_STEP(ui, u[ui].nat ? u[ui].nat : 1u);
            }
            long adv = sps
                ? (long)((long double)(out_pos + W - out_base) * (long double)scale_f)
                : (long)((double)(out_pos + W - out_base) * scale);
            long ideal = (long)in_base + adv;
            if (ideal < 0) ideal = 0;
            long delta = ideal - (long)(rp + W);
            int in_sync = delta < (long)hop && delta >= -(long)hop;
            int short_input = (long)n < ideal + (long)W + (long)hop;
            if (out_reserve(o, W) != 0) { rc = -1; goto out; }
            if (getenv("SPFY_RFX_TRACE"))
                fprintf(stderr, "frame out=%zu rp=%zu ideal=%ld unit=%zu scale=%.4f %s\n",
                        o->n, rp, ideal, ui, sps ? (double)scale_f : scale,
                        (in_sync || short_input) ? "copy" : "resync");
            if (in_sync || short_input) {
                for (uint32_t c = 0; c < a->nch; ++c)
                    for (size_t j = 0; j < W; ++j)
                        o->ch[c][o->n + j] = (float)at(a->ch[c], n, rp + j);
            } else {
                long base_l = ideal - (long)W - (long)hop;
                size_t base = base_l < 0 ? 0u : (size_t)base_l;
                size_t np = base + find_lag(mix, n, rp, base, g);
                if (getenv("SPFY_RFX_TRACE"))
                    fprintf(stderr, "  -> np=%zu (jump %+ld)\n", np, (long)np - (long)rp);
                for (uint32_t c = 0; c < a->nch; ++c)
                    for (size_t j = 0; j < W; ++j)
                        o->ch[c][o->n + j] =
                            (float)(at(a->ch[c], n, np + j) * win_in[j]
                                    + at(a->ch[c], n, rp + j) * win_out[j]);
                rp = np;
                st->resyncs++;
            }
            o->n += W;
            rp += W;
            out_pos += W;
            st->frames++;
        }
#undef RFX_STEP
    }
done:
    if (emit_copy(o, a, rp, hop) != 0) rc = -1;
out:
    free(mix);
    free(win_in);
    free(win_out);
    return rc;
}

static int run_engine(const rfx_audio_t *a, const rfx_unit_t *u, size_t nu,
                      double factor, const char *out_path)
{
    if (a->nch != 1u || (a->sr != 8000u && a->sr != 16000u)) {
        fprintf(stderr, "--engine needs 8 or 16 kHz mono input\n");
        return -1;
    }
    uint32_t sps = a->sr / 1000u;
    spfy_wsola_unit_t *pl = (spfy_wsola_unit_t *)calloc(nu ? nu : 1u, sizeof *pl);
    size_t pad = 2048u;
    int16_t *buf = (int16_t *)calloc(a->n + pad, sizeof *buf);
    if (!pl || !buf) { free(pl); free(buf); return -1; }
    for (size_t i = 0; i < nu; ++i) {
        pl[i].nat_ms = (int32_t)(u[i].nat / sps);
        pl[i].tgt_ms = (float)((double)pl[i].nat_ms * factor);
        pl[i].plosive = (uint8_t)(u[i].plosive ? 1 : 0);
    }
    for (size_t i = 0; i < a->n; ++i) {
        double d = (double)a->ch[0][i] * 32768.0;
        if (d > 32767.0) d = 32767.0;
        if (d < -32768.0) d = -32768.0;
        buf[i] = (int16_t)lrint(d);
    }
    spfy_wav_writer_t w;
    memset(&w, 0, sizeof w);
    int rc = -1;
    if (spfy_wav_open(&w, out_path, a->sr) == SPFY_OK) {
        spfy_wsola_streamer_t s;
        spfy_wsola_init(&s, &w);
        spfy_wsola_set_time_scale(&s, 1);
        spfy_wsola_set_unit_plan(&s, pl, nu);
        spfy_wsola_set_span_limit(&s, a->n);
        if (spfy_wsola_push_engine(&s, buf, a->n + pad, 0, a->n) == SPFY_OK
                && spfy_wsola_flush(&s) == SPFY_OK)
            rc = 0;
        if (spfy_wav_close(&w) != SPFY_OK) rc = -1;
        if (rc == 0)
            fprintf(stdout, "engine: %zu -> %u samples\n", a->n,
                    (unsigned)w.n_samples_written);
    }
    free(pl);
    free(buf);
    return rc;
}

/* --spans: the rendered file cut at the engine's own span starts, each span
 * pushed through spfy_wsola_push_engine in order, so the stretch happens
 * inside spans and the engine's join runs between them -- the engine's
 * structure fed rendered audio instead of recordings.
 *
 * File format, samples for spans, whole ms for units:
 *     span <start> <end>
 *     u <nat_ms> <plosive 0|1>      (one per unit of that span)        */
typedef struct {
    size_t start, end, u0, nu;
} rfx_span_t;

static int run_spans(const rfx_audio_t *a, const char *spans_path, double factor,
                     const char *out_path)
{
    if (a->nch != 1u || (a->sr != 8000u && a->sr != 16000u)) {
        fprintf(stderr, "--spans needs 8 or 16 kHz mono input\n");
        return -1;
    }
    FILE *f = fopen(spans_path, "r");
    if (!f) { perror(spans_path); return -1; }
    size_t ns = 0, cs = 64, nu = 0, cu = 1024;
    rfx_span_t *sp = (rfx_span_t *)calloc(cs, sizeof *sp);
    spfy_wsola_unit_t *pl = (spfy_wsola_unit_t *)calloc(cu, sizeof *pl);
    if (!sp || !pl) { fclose(f); free(sp); free(pl); return -1; }
    char line[256];
    while (fgets(line, sizeof line, f)) {
        unsigned long s0, e0;
        long nat;
        int plo;
        if (sscanf(line, "span %lu %lu", &s0, &e0) == 2) {
            if (ns == cs) {
                cs *= 2u;
                rfx_span_t *n2 = (rfx_span_t *)realloc(sp, cs * sizeof *sp);
                if (!n2) break;
                sp = n2;
            }
            sp[ns].start = (size_t)s0;
            sp[ns].end = (size_t)e0;
            sp[ns].u0 = nu;
            sp[ns].nu = 0;
            ++ns;
        } else if (sscanf(line, "u %ld %d", &nat, &plo) == 2 && ns) {
            if (nu == cu) {
                cu *= 2u;
                spfy_wsola_unit_t *n2 = (spfy_wsola_unit_t *)realloc(pl, cu * sizeof *pl);
                if (!n2) break;
                pl = n2;
            }
            pl[nu].nat_ms = (int32_t)nat;
            pl[nu].tgt_ms = (float)((double)nat * factor);
            pl[nu].plosive = (uint8_t)(plo ? 1 : 0);
            ++nu;
            sp[ns - 1u].nu++;
        }
    }
    fclose(f);

    spfy_wav_writer_t w;
    memset(&w, 0, sizeof w);
    int rc = -1;
    if (spfy_wav_open(&w, out_path, a->sr) == SPFY_OK) {
        spfy_wsola_streamer_t s;
        spfy_wsola_init(&s, &w);
        spfy_wsola_set_time_scale(&s, 1);
        size_t W = s.W, over = s.corr + W + 100u;
        rc = 0;
        for (size_t i = 0; i < ns && rc == 0; ++i) {
            size_t st = sp[i].start, en = sp[i].end > a->n ? a->n : sp[i].end;
            if (en <= st || sp[i].nu == 0) continue;
            size_t pre = st < W ? st : W;
            size_t len = pre + (en - st) + over;
            int16_t *buf = (int16_t *)calloc(len, sizeof *buf);
            if (!buf) { rc = -1; break; }
            for (size_t j = 0; j < len; ++j) {
                size_t k = st - pre + j;
                double d = k < a->n ? (double)a->ch[0][k] * 32768.0 : 0.0;
                if (d > 32767.0) d = 32767.0;
                if (d < -32768.0) d = -32768.0;
                buf[j] = (int16_t)lrint(d);
            }
            size_t lim = pre + (en - st) + s.corr;
            if (st - pre + lim > a->n) lim = a->n - (st - pre);
            spfy_wsola_set_unit_plan(&s, pl + sp[i].u0, sp[i].nu);
            spfy_wsola_set_span_limit(&s, lim);
            if (spfy_wsola_push_engine(&s, buf, len, pre, en - st) != SPFY_OK) rc = -1;
            spfy_wsola_set_unit_plan(&s, NULL, 0);
            free(buf);
        }
        if (rc == 0 && spfy_wsola_flush(&s) != SPFY_OK) rc = -1;
        if (spfy_wav_close(&w) != SPFY_OK) rc = -1;
        if (rc == 0)
            fprintf(stdout, "spans: %zu spans, %zu units, %zu -> %u samples\n", ns, nu,
                    a->n, (unsigned)w.n_samples_written);
    }
    free(sp);
    free(pl);
    return rc;
}

static void usage(const char *exe)
{
    fprintf(stderr,
        "usage: %s <in.wav> <out.wav> <rate%%> [options]\n"
        "  rate%%            33..300, as \\!rpN: 50 = half speed, 200 = double\n"
        "  --labels <file>  .phn (spfy_dumpwav), .plan, or Audacity label .txt;\n"
        "                   stop/affricate labels are never stretched\n"
        "  --whole-phones   one unit per label instead of two halfphones\n"
        "  --engine         run spfy_wsola_push_engine (8/16 kHz mono only)\n"
        "  --engine-numerics  generalised walk with the engine's ms/float32\n"
        "                   rounding (control for --engine)\n"
        "  --spans <file>   per-span engine stretch at known span starts\n"
        "                   (8/16 kHz mono; experiment arm S)\n"
        "  --pcm16          write 16-bit PCM instead of 32-bit float\n"
        "  --analysis <wav> lag search on this signal (same rate/length)\n"
        "  --source-hp <Hz> lag search on the mix with this bass cut undone\n",
        exe);
}

int main(int argc, char **argv)
{
    if (argc < 4) { usage(argv[0]); return 1; }
    const char *in_path = argv[1], *out_path = argv[2];
    double rate = atof(argv[3]);
    const char *labels = NULL, *spans = NULL, *analysis = NULL;
    int engine = 0, pcm16 = 0, halves = 1, eng_num = 0;
    for (int i = 4; i < argc; ++i) {
        if (!strcmp(argv[i], "--labels") && i + 1 < argc) labels = argv[++i];
        else if (!strcmp(argv[i], "--analysis") && i + 1 < argc) analysis = argv[++i];
        else if (!strcmp(argv[i], "--source-hp") && i + 1 < argc) g_source_fc = atof(argv[++i]);
        else if (!strcmp(argv[i], "--spans") && i + 1 < argc) spans = argv[++i];
        else if (!strcmp(argv[i], "--engine")) engine = 1;
        else if (!strcmp(argv[i], "--engine-numerics")) eng_num = 1;
        else if (!strcmp(argv[i], "--pcm16")) pcm16 = 1;
        else if (!strcmp(argv[i], "--whole-phones")) halves = 0;
        else { usage(argv[0]); return 1; }
    }
    if (!(rate >= 33.0 && rate <= 300.0)) {
        fprintf(stderr, "rate must be 33..300\n");
        return 1;
    }
    double factor = 100.0 / rate;

    rfx_audio_t a, an;
    if (wav_read(in_path, &a) != 0) return 1;
    if (analysis) {
        if (wav_read(analysis, &an) != 0) { audio_free(&a); return 1; }
        if (an.sr != a.sr) {
            fprintf(stderr, "--analysis must match the input's rate\n");
            audio_free(&a);
            audio_free(&an);
            return 1;
        }
        g_analysis = &an;
    }
    if (spans) {
        int src = run_spans(&a, spans, factor, out_path);
        audio_free(&a);
        if (src != 0) { fprintf(stderr, "failed\n"); return 1; }
        return 0;
    }
    rfx_seg_t *seg = NULL;
    size_t nseg = 0;
    if (labels && segs_read(labels, a.sr, &seg, &nseg) != 0) { audio_free(&a); return 1; }
    uint32_t sps = (engine || eng_num) ? a.sr / 1000u : 0u;
    if ((engine || eng_num) && (sps == 0u || a.sr % 1000u != 0u)) {
        fprintf(stderr, "--engine/--engine-numerics need a whole-kHz rate\n");
        audio_free(&a);
        free(seg);
        return 1;
    }
    size_t nu = 0;
    rfx_unit_t *u = plan_build(seg, nseg, a.n, factor, halves,
                               sps ? (size_t)sps : 1u, &nu);
    free(seg);
    if (!u) { audio_free(&a); return 1; }

    int rc;
    if (engine) {
        rc = run_engine(&a, u, nu, factor, out_path);
    } else {
        rfx_geom_t g = geom_for(a.sr);
        rfx_out_t o;
        memset(&o, 0, sizeof o);
        o.nch = a.nch;
        o.ch = (float **)calloc(a.nch, sizeof *o.ch);
        rfx_stats_t st = {0, 0, 0};
        rc = o.ch ? walk(&a, u, nu, &g, sps, factor, &o, &st) : -1;
        if (rc == 0) rc = wav_write(out_path, o.ch, o.nch, o.n, a.sr, pcm16);
        if (rc == 0)
            fprintf(stdout,
                    "%zu -> %zu samples (x%.4f, ideal x%.4f) @ %u Hz, %u ch; "
                    "W=%zu hop=%zu corr=%zu stride=%zu; units=%zu frames=%zu "
                    "resyncs=%zu passthru=%zu\n",
                    a.n, o.n, a.n ? (double)o.n / (double)a.n : 0.0, factor,
                    (unsigned)a.sr, (unsigned)a.nch, g.W, g.hop, g.corr,
                    g.stride, nu, st.frames, st.resyncs, st.passthru_units);
        if (o.ch) {
            for (uint32_t c = 0; c < o.nch; ++c) free(o.ch[c]);
            free(o.ch);
        }
    }
    free(u);
    audio_free(&a);
    if (g_analysis) audio_free(&an);
    if (rc != 0) { fprintf(stderr, "failed\n"); return 1; }
    return 0;
}
