/* The learned 2.1.5 selector in C against reference values from the Python
 * it was built in (reveng/s215/tom_chain.py --golden, s215_pack.py gold).
 *   spfy_s215_check MODEL.s215 [--fe DIR] CLIP.gold [CLIP.gold ...]
 * Per stage: how many values agree exactly and the largest difference; then
 * the picks. Gold file layout: s215_pack.py. */
#include "../usel/s215.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

typedef struct { const uint8_t *p, *end; } rd_t;

static const void *take(rd_t *r, size_t n)
{
    if ((size_t)(r->end - r->p) < n) { fprintf(stderr, "gold file is short\n"); exit(1); }
    const void *q = r->p;
    r->p += n;
    return q;
}

static uint32_t u32(rd_t *r) { uint32_t v; memcpy(&v, take(r, 4), 4); return v; }

/* Arrays are copied out: the file gives no alignment. */
static void *copy(rd_t *r, size_t n)
{
    void *q = malloc(n ? n : 1u);
    if (!q) exit(1);
    memcpy(q, take(r, n), n);
    return q;
}

static uint8_t *slurp(const char *path, size_t *n)
{
    FILE *f = fopen(path, "rb");
    if (!f) { perror(path); exit(1); }
    fseek(f, 0, SEEK_END);
    long sz = ftell(f);
    fseek(f, 0, SEEK_SET);
    uint8_t *b = (uint8_t *)malloc((size_t)sz ? (size_t)sz : 1u);
    if (!b || fread(b, 1, (size_t)sz, f) != (size_t)sz) exit(1);
    fclose(f);
    *n = (size_t)sz;
    return b;
}

typedef struct { uint64_t n, bad; double max; } cmp_t;

static void cmp_f32(cmp_t *c, const float *a, const float *b, size_t n)
{
    for (size_t i = 0; i < n; ++i) {
        ++c->n;
        if (memcmp(&a[i], &b[i], 4) != 0 && !(a[i] == b[i])) {
            ++c->bad;
            double d = fabs((double)a[i] - (double)b[i]);
            if (d > c->max || __builtin_isnan(d)) c->max = d;
        }
    }
}

static void cmp_f64(cmp_t *c, const double *a, const double *b, size_t n)
{
    for (size_t i = 0; i < n; ++i) {
        ++c->n;
        if (memcmp(&a[i], &b[i], 8) != 0 && !(a[i] == b[i])) {
            ++c->bad;
            double d = fabs(a[i] - b[i]);
            if (d > c->max || __builtin_isnan(d)) c->max = d;
        }
    }
}

typedef struct {
    uint64_t slots, tgt_bad, cand_bad, pair_sets_bad, pair_slots, picks, picks_bad;
    cmp_t F, z, look, e, uc, pair_e, brk, propx, props;
    uint64_t fe_clips, fe_bad;
    double seconds, prop_seconds;
} tally_t;

static const char *g_fe_dir;

typedef struct {
    uint32_t valid, n, n_pairs;
    int32_t  tgt[7];
    int32_t *cand, *pair_cand, *pair_prev;
    float   *F, *look, *e, *uc, *pair_cost, *pair_e;
    double  *z;
} gold_t;

static void check_clip(const spfy_s215_t *m, const char *path, tally_t *ty)
{
    size_t n_buf;
    uint8_t *buf = slurp(path, &n_buf);
    rd_t r = { buf, buf + n_buf };
    if (memcmp(take(&r, 4), "GOLD", 4) != 0 || u32(&r) != 1u) { fprintf(stderr, "%s: not a gold file\n", path); exit(1); }
    uint32_t NF = u32(&r), n = u32(&r), n_stretch = u32(&r);
    if (NF != m->NF) { fprintf(stderr, "%s: %u features, the model has %u\n", path, NF, m->NF); exit(1); }
    spfy_s215_text_t t;
    memset(&t, 0, sizeof t);
    t.n_phones = n;
    t.label  = (const int32_t *)copy(&r, (size_t)n * 4u);
    t.cat    = (const int32_t *)copy(&r, (size_t)n * 4u);
    t.phrase = (const int32_t *)copy(&r, (size_t)n * 4u);
    t.edge   = (const int32_t *)copy(&r, (size_t)n * 4u);
    double *tg64 = (double *)copy(&r, (size_t)n * 2u * 5u * 8u);
    float *tg = (float *)malloc((size_t)n * 10u * sizeof *tg);
    if (!tg) exit(1);
    for (size_t i = 0; i < (size_t)n * 10u; ++i) tg[i] = (float)tg64[i];
    t.tg  = tg;
    t.brk = (const float *)copy(&r, (size_t)n * SPFY_S215_NBRK * 4u);
    uint32_t np = u32(&r), npx = u32(&r);
    if (np != m->NPROP || npx != SPFY_S215_NPX) { fprintf(stderr, "%s: learned-target shape differs\n", path); exit(1); }
    t.props = (const float *)copy(&r, (size_t)n * 2u * np * 4u);
    t.propx = (const float *)copy(&r, (size_t)n * 2u * npx * 4u);

    /* With --fe DIR the utterance is built here from the front end's own
     * output (DIR/<clip>.fe) and the stock targets alone; everything after
     * runs on that, not on the reference's copy. */
    spfy_s215_utt_t utt;
    memset(&utt, 0, sizeof utt);
    const spfy_s215_text_t *use = &t;
    if (g_fe_dir) {
        char fe_path[1024];
        const char *base = strrchr(path, '/');
        base = base ? base + 1 : path;
        size_t stem = strlen(base) >= 5 ? strlen(base) - 5 : 0;
        snprintf(fe_path, sizeof fe_path, "%s/%.*s.fe", g_fe_dir, (int)stem, base);
        size_t fe_n;
        uint8_t *fe = slurp(fe_path, &fe_n);
        if (spfy_s215_parse_fe(m, (const char *)fe, fe_n, &utt) != 0) exit(1);
        free(fe);
        ++ty->fe_clips;
        if (utt.t.n_phones != n) {
            printf("   %s: %u sounds here, %u in the reference\n", path, utt.t.n_phones, n);
            ++ty->fe_bad;
        } else {
            int same = memcmp(utt.label, t.label, (size_t)n * 4u) == 0 && memcmp(utt.cat, t.cat, (size_t)n * 4u) == 0
                    && memcmp(utt.phrase, t.phrase, (size_t)n * 4u) == 0 && memcmp(utt.edge, t.edge, (size_t)n * 4u) == 0;
            ty->fe_bad += !same;
            if (utt.brk) cmp_f32(&ty->brk, t.brk, utt.brk, (size_t)n * SPFY_S215_NBRK);
            else ++ty->fe_bad;
            clock_t t0 = clock();
            if (spfy_s215_learned_targets(m, &utt, tg) != 0) exit(1);
            ty->prop_seconds += (double)(clock() - t0) / CLOCKS_PER_SEC;
            if (utt.props) {
                cmp_f32(&ty->propx, t.propx, utt.propx, (size_t)n * 2u * npx);
                cmp_f32(&ty->props, t.props, utt.props, (size_t)n * 2u * np);
                use = &utt.t;
            }
        }
    }

    for (uint32_t si = 0; si < n_stretch; ++si) {
        uint32_t n_slots = u32(&r);
        int32_t *slots = (int32_t *)copy(&r, (size_t)n_slots * 4u);
        int32_t *gpicks = (int32_t *)copy(&r, (size_t)n_slots * 4u);
        gold_t *g = (gold_t *)calloc(n_slots ? n_slots : 1u, sizeof *g);
        spfy_s215_slot_t *sl = (spfy_s215_slot_t *)calloc(n_slots ? n_slots : 1u, sizeof *sl);
        int32_t *picks = (int32_t *)malloc((n_slots ? n_slots : 1u) * sizeof *picks);
        if (!g || !sl || !picks) exit(1);
        for (uint32_t k = 0; k < n_slots; ++k) {
            g[k].valid = u32(&r);
            if (!g[k].valid) continue;
            memcpy(g[k].tgt, take(&r, 28), 28);
            size_t nc = g[k].n = u32(&r);
            g[k].cand = (int32_t *)copy(&r, nc * 4u);
            g[k].F    = (float *)copy(&r, nc * NF * 4u);
            g[k].z    = (double *)copy(&r, nc * 8u);
            g[k].look = (float *)copy(&r, nc * SPFY_S215_LOOK * 4u);
            g[k].e    = (float *)copy(&r, nc * 4u);
            g[k].uc   = (float *)copy(&r, nc * 4u);
            size_t pn = g[k].n_pairs = u32(&r);
            g[k].pair_cand = (int32_t *)copy(&r, pn * 4u);
            g[k].pair_prev = (int32_t *)copy(&r, pn * 4u);
            g[k].pair_cost = (float *)copy(&r, pn * 4u);
            g[k].pair_e    = (float *)copy(&r, pn * 4u);
        }
        clock_t t0 = clock();
        if (spfy_s215_prepare(m, use, slots, n_slots, sl) != 0 || spfy_s215_decode(m, sl, n_slots, picks) != 0) {
            fprintf(stderr, "%s stretch %u: the selector failed\n", path, si);
            exit(1);
        }
        ty->seconds += (double)(clock() - t0) / CLOCKS_PER_SEC;
        for (uint32_t k = 0; k < n_slots; ++k) {
            if (gpicks[k] >= 0 || picks[k] >= 0) {
                ++ty->picks;
                ty->picks_bad += gpicks[k] != picks[k];
            }
            if (!g[k].valid) continue;
            ++ty->slots;
            int32_t c, tl[4], cat, edge;
            spfy_s215_target(m, use, (uint32_t)slots[k], &c, tl, &cat, &edge);
            int32_t mine[7] = { c, tl[0], tl[1], tl[2], tl[3], cat, edge };
            ty->tgt_bad += memcmp(g[k].tgt, mine, sizeof mine) != 0;
            if (sl[k].n != g[k].n || memcmp(sl[k].cand, g[k].cand, (size_t)g[k].n * 4u) != 0) {
                if (ty->cand_bad < 3)
                    printf("   candidates differ: %s stretch %u slot %d: %u here, %u in the reference\n", path, si, slots[k], sl[k].n, g[k].n);
                ++ty->cand_bad;
                continue;
            }
            size_t nc = g[k].n;
            cmp_f32(&ty->F, g[k].F, sl[k].F, nc * NF);
            cmp_f64(&ty->z, g[k].z, sl[k].z, nc);
            cmp_f32(&ty->look, g[k].look, sl[k].look, nc * SPFY_S215_LOOK);
            cmp_f32(&ty->e, g[k].e, sl[k].e, nc);
            cmp_f32(&ty->uc, g[k].uc, sl[k].uc, nc);
            ++ty->pair_slots;
            if (sl[k].n_pairs != g[k].n_pairs
                || memcmp(sl[k].pair_cand, g[k].pair_cand, (size_t)g[k].n_pairs * 4u) != 0
                || memcmp(sl[k].pair_prev, g[k].pair_prev, (size_t)g[k].n_pairs * 4u) != 0
                || memcmp(sl[k].pair_cost, g[k].pair_cost, (size_t)g[k].n_pairs * 4u) != 0) {
                ++ty->pair_sets_bad;
            } else {
                cmp_f32(&ty->pair_e, g[k].pair_e, sl[k].pair_e, g[k].n_pairs);
            }
        }
        for (uint32_t k = 0; k < n_slots; ++k) {
            free(g[k].cand);  free(g[k].F);  free(g[k].z);  free(g[k].look);  free(g[k].e);  free(g[k].uc);
            free(g[k].pair_cand);  free(g[k].pair_prev);  free(g[k].pair_cost);  free(g[k].pair_e);
        }
        spfy_s215_slots_free(sl, n_slots);
        free(sl);
        free(g);
        free(picks);
        free(gpicks);
        free(slots);
    }
    free((void *)t.label);  free((void *)t.cat);  free((void *)t.phrase);  free((void *)t.edge);
    free(tg64);  free(tg);  free((void *)t.brk);  free((void *)t.props);  free((void *)t.propx);
    spfy_s215_utt_free(&utt);
    free(buf);
}

static void line(const char *what, const cmp_t *c)
{
    printf("%-44s %llu of %llu differ", what, (unsigned long long)c->bad, (unsigned long long)c->n);
    if (c->bad) printf(", largest difference %.3g", c->max);
    printf("\n");
}

int main(int argc, char **argv)
{
    if (argc < 3) {
        fprintf(stderr, "usage: %s MODEL.s215 CLIP.gold [CLIP.gold ...]\n", argv[0]);
        return 2;
    }
    spfy_s215_t m;
    if (spfy_s215_load(argv[1], &m) != 0) {
        fprintf(stderr, "%s: cannot load\n", argv[1]);
        return 1;
    }
    printf("model: %u units, %u features per row, %u learned targets, %u vendor lists, %u classes\n",
           m.n_units, m.NF, m.NPROP, m.n_lists, m.n_classes);
    tally_t ty;
    memset(&ty, 0, sizeof ty);
    for (int i = 2; i < argc; ++i) {
        if (strcmp(argv[i], "--fe") == 0 && i + 1 < argc) g_fe_dir = argv[++i];
    }
    for (int i = 2; i < argc; ++i) {
        if (strcmp(argv[i], "--fe") == 0) { ++i; continue; }
        check_clip(&m, argv[i], &ty);
    }
    if (g_fe_dir) {
        printf("built here from the front end's output: %llu clips; text structure differs on %llu; learned targets took %.1f s\n",
               (unsigned long long)ty.fe_clips, (unsigned long long)ty.fe_bad, ty.prop_seconds);
        line("break features", &ty.brk);
        line("learned-target inputs", &ty.propx);
        line("learned targets", &ty.props);
    }
    printf("slots with candidates: %llu; selector time %.1f s (%.2f ms per slot)\n", (unsigned long long)ty.slots, ty.seconds,
           ty.slots ? 1000.0 * ty.seconds / (double)ty.slots : 0.0);
    printf("%-44s %llu differ\n", "text structure per slot", (unsigned long long)ty.tgt_bad);
    printf("%-44s %llu of %llu differ\n", "candidate sets", (unsigned long long)ty.cand_bad, (unsigned long long)ty.slots);
    line("feature values", &ty.F);
    line("stay/leave scores (double)", &ty.z);
    line("look-ahead values", &ty.look);
    line("landing costs", &ty.e);
    line("per-unit costs", &ty.uc);
    printf("%-44s %llu of %llu differ\n", "listed-pair sets (which pairs, table cost)", (unsigned long long)ty.pair_sets_bad, (unsigned long long)ty.pair_slots);
    line("landing costs with the previous unit known", &ty.pair_e);
    printf("%-44s %llu of %llu differ\n", "PICKS", (unsigned long long)ty.picks_bad, (unsigned long long)ty.picks);
    spfy_s215_free(&m);
    return 0;
}
