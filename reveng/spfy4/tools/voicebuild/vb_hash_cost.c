/* vb_hash_cost -- compute join costs and emit a packed `hash` chunk.
 *
 * A hash MISS costs MISSING_JOIN_COST (1000.0) while every stored cost on a
 * shipped voice is O(1) -- tom median 0.871 (p25 0.64, p99 3.12), jill median
 * 1.688 -- so MEMBERSHIP dominates the exact value. What matters most is that
 * every join the selector will plausibly want is present at all.
 *
 * WHICH PAIRS. Not "all units of the right class": that is 287k x ~14k
 * distance evaluations. Instead use the triphone the unit already carries.
 * Each unit's prsl key is left*10000 + centre*100 + right, so the units that
 * can sensibly precede r are exactly those whose own (centre, right) equals
 * r's (left, centre) -- units that were themselves followed by r's phone in
 * their own recording. That is both a far smaller set and a better one.
 * ⚠ Matched on PHONE ids, with the side bit shifted out of every component;
 * see the comment at the bucketing loop for what matching them verbatim cost.
 *
 * COST. Log band energies over a 10 ms window either side of the join, mean
 * removed so a gain difference does not read as a spectral one, then
 * Euclidean distance. Scaled to sit on the vendors' range.
 *
 * Build: build_hash_pack.bat   Run: vb_hash_cost <vin> <vdb> <keys> <out.chunk>
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <math.h>
#include <time.h>
#ifdef _OPENMP
#include <omp.h>
#endif

/* Wall clock. clock() counts CPU time across all threads on some runtimes,
 * which would report a parallel speedup as a slowdown. */
static double wall(void)
{
#ifdef _OPENMP
    return omp_get_wtime();
#else
    return (double)clock() / CLOCKS_PER_SEC;
#endif
}

#define XOR_KEY 0xCE
#define NBAND   13
#define WIN     80        /* 10 ms at 8 kHz */
/* How many left candidates to keep per right unit. Runtime, via VB_KBEST, so
 * that raising it is a MEASUREMENT rather than a rebuild: with the pair space
 * corrected to the DP's own pools, whether a higher cap lowers the miss rate
 * is exactly the test for whether truncation is what remains. */
#define KBEST_MAX 256
#define KBEST_DEF 12
#define ADJBEST_MAX 32
#define TARGET_MEDIAN 1.0
/* Weight on the energy-step term, and the log-energy below which a boundary
 * frame counts as silent. Both runtime (VB_WNRG / VB_SILNRG) so a change is a
 * measurement. NRG_W is squared-distance units, matching `d`. */
#define NRG_W_DEF 0.5
#define SIL_NRG   1.0
/* How many near-zero-cost partners one right unit may keep. A unit whose head
 * is silent is genuinely free to join anything else silent, so ONE such pair
 * is correct and useful -- ten of them is the budget gone. */
#define ZERO_KEEP 1
#define ZERO_EPS2 1e-4

static uint32_t rd32(const uint8_t *p)
{
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8)
         | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}
static uint16_t rd16(const uint8_t *p)
{
    return (uint16_t)((uint16_t)p[0] | ((uint16_t)p[1] << 8));
}

static const uint8_t *find_chunk(const uint8_t *buf, size_t n, size_t start,
                                 const char *tag, uint32_t *out_size)
{
    size_t p = start;
    while (p + 8 <= n) {
        uint32_t sz = rd32(buf + p + 4);
        if (memcmp(buf + p, tag, 4) == 0) { *out_size = sz; return buf + p + 8; }
        p += 8 + sz + (sz & 1);
    }
    return NULL;
}

static uint8_t *slurp_xor(const char *path, size_t *n)
{
    FILE *f = fopen(path, "rb");
    if (!f) return NULL;
    fseek(f, 0, SEEK_END); long sz = ftell(f); fseek(f, 0, SEEK_SET);
    uint8_t *b = (uint8_t *)malloc((size_t)sz);
    if (!b || fread(b, 1, (size_t)sz, f) != (size_t)sz) { fclose(f); return NULL; }
    fclose(f);
    for (long i = 0; i < sz; ++i) b[i] ^= XOR_KEY;
    *n = (size_t)sz;
    return b;
}

/* G.711 mu-law -> linear. */
static int16_t ulaw2lin(uint8_t u)
{
    u = ~u;
    int t = ((u & 0x0F) << 3) + 0x84;
    t <<= (u & 0x70) >> 4;
    t -= 0x84;
    return (int16_t)((u & 0x80) ? -t : t);
}

/* Log band energies of one WIN-sample frame, mean removed.
 *
 * Returns the MEAN it removed, which is the frame's overall log energy. Mean
 * removal is what makes the cost gain-invariant, and that is right for speech
 * -- but it also makes every SILENT frame identical. A digitally silent
 * u-law window decodes to all zeros, so every band is log(1) = 0, the mean is
 * 0, and two silences score EXACTLY 0 apart. Measured on crsmara2s: 17.6% of
 * the costed pairs were exact zeros and 48.5% were below 0.001, and 40,631
 * right units spent their whole KBEST budget on them. The energy is carried
 * back so the caller can weight it in and so a silent boundary is not
 * confusable with a quiet one. */
static float frame_feat(const int16_t *x, int n, float *out)
{
    static int init = 0;
    static float cs[NBAND][WIN], sn[NBAND][WIN];
    if (!init) {
        for (int b = 0; b < NBAND; ++b) {
            /* Bands spread over 0..4 kHz; k is the DFT bin at 8 kHz / WIN. */
            double f = 120.0 + b * (3600.0 / (NBAND - 1));
            double w = 2.0 * M_PI * f / 8000.0;
            for (int i = 0; i < WIN; ++i) {
                cs[b][i] = (float)cos(w * i);
                sn[b][i] = (float)sin(w * i);
            }
        }
        init = 1;
    }
    float mean = 0.0f;
    for (int b = 0; b < NBAND; ++b) {
        float re = 0.0f, im = 0.0f;
        for (int i = 0; i < n; ++i) {
            float v = (float)x[i];
            re += v * cs[b][i];
            im += v * sn[b][i];
        }
        float e = logf(re * re + im * im + 1.0f);
        out[b] = e;
        mean += e;
    }
    mean /= NBAND;
    for (int b = 0; b < NBAND; ++b) out[b] -= mean;   /* gain-invariant */
    return mean;
}

typedef struct { uint32_t l, r; float cost; } pair_t;

static int pair_cmp(const void *a, const void *b)
{
    const pair_t *x = (const pair_t *)a, *y = (const pair_t *)b;
    if (x->r != y->r) return x->r < y->r ? -1 : 1;
    if (x->l != y->l) return x->l < y->l ? -1 : 1;
    return x->cost < y->cost ? -1 : (x->cost > y->cost);
}

/* Collapse duplicate (l, r), keeping the cheapest. In place; returns the new
 * count. vb_hash_pack maps a pair to exactly one cell, so a duplicate is not
 * merely wasteful -- the later copy silently wins. */
static size_t dedup_pairs(pair_t *p, size_t n)
{
    if (!n) return 0;
    qsort(p, n, sizeof *p, pair_cmp);
    size_t w = 1;
    for (size_t i = 1; i < n; ++i) {
        if (p[i].l == p[w - 1].l && p[i].r == p[w - 1].r) continue;
        p[w++] = p[i];
    }
    return w;
}

/* Scale to the vendors' range (median ~1) and write the pairs file. */
static int scale_and_write(pair_t *pairs, size_t n_pair, uint32_t n_units,
                           const char *path)
{
    if (!n_pair) { fprintf(stderr, "no pairs\n"); return 1; }
    float *tmp = (float *)malloc(sizeof(float) * n_pair);
    if (!tmp) { fprintf(stderr, "oom\n"); return 1; }
    size_t step = n_pair > 200000 ? n_pair / 200000 : 1, m = 0;
    for (size_t i = 0; i < n_pair; i += step) tmp[m++] = pairs[i].cost;
    for (size_t i = 1; i < m; ++i) {
        float v = tmp[i]; size_t j = i;
        while (j && tmp[j - 1] > v) { tmp[j] = tmp[j - 1]; --j; }
        tmp[j] = v;
    }
    /* ⭐ THE SCALE IS A JOIN-COUNT KNOB, not cosmetics. A same-recording
     * continuation costs 0 and a whitelisted splice costs this, so the ratio
     * between them is the entire price of breaking a run. Fixing coverage
     * alone took hash hits from 40% to 77% and pushed the splice count UP,
     * 2,115 -> 2,577 over 60 prose lines, because a 0.8 splice is cheap
     * enough to be worth a slightly better target fit. The vendors sit at
     * tom 0.871 / jill 1.688. VB_TARGET_MEDIAN sweeps it. */
    double tgt = TARGET_MEDIAN;
    {
        const char *e = getenv("VB_TARGET_MEDIAN");
        if (e && *e) tgt = atof(e);
        if (tgt <= 0.0) tgt = TARGET_MEDIAN;
    }
    double med = m ? tmp[m / 2] : 1.0;
    double scale = med > 1e-9 ? tgt / med : 1.0;
    for (size_t i = 0; i < n_pair; ++i) pairs[i].cost *= (float)scale;
    printf("  raw median %.4f -> scaled by %.4f\n", med, scale);
    free(tmp);

    FILE *of = fopen(path, "wb");
    if (!of) { fprintf(stderr, "cannot write %s\n", path); return 1; }
    uint32_t hdr[2] = { n_units, (uint32_t)n_pair };
    fwrite(hdr, 4, 2, of);
    fwrite(pairs, sizeof(pair_t), n_pair, of);
    fclose(of);
    printf("  wrote %zu pairs to %s\n", n_pair, path);
    return 0;
}

/* ---- pool mode -------------------------------------------------------
 * The triphone bucket above is the wrong pair space, not a truncated one:
 * `vb_hash_why.py` measured 31.4% of real joins with a left unit that is not
 * in the bucket AT ALL, so no KBEST would ever reach them. The space the DP
 * actually draws from is its own preselection pools -- a join can only be
 * (someone from slot i's pool -> someone from slot i+1's pool) -- which
 * `vb_poolcap.py` harvests from SPFY_UID_DUMP `cands` records.
 *
 * This is in C because it does not fit anywhere else: the cross product runs
 * to ~709M evaluations for 40 lines and ~235B corpus-wide. As Python set
 * insertions that is not slow, it is infeasible (it hung for ten minutes
 * producing nothing); at 13 bands per evaluation it is a few seconds here.
 *
 * File: 'VBPL', u32 n_pools, {u32 n, u32 uids[n]}*, u32 n_adj, {u32 L,u32 R}*
 */
typedef struct {
    uint32_t n_pools, n_adj;
    uint32_t **pool, *pool_n;
    uint32_t *adj_l, *adj_r;
} pools_t;

static int load_pools(const char *path, pools_t *p)
{
    FILE *f = fopen(path, "rb");
    if (!f) { fprintf(stderr, "cannot read %s\n", path); return 0; }
    char magic[4];
    if (fread(magic, 1, 4, f) != 4 || memcmp(magic, "VBPL", 4)) {
        fprintf(stderr, "%s: bad magic\n", path); fclose(f); return 0;
    }
    if (fread(&p->n_pools, 4, 1, f) != 1) { fclose(f); return 0; }
    p->pool = (uint32_t **)malloc(sizeof(uint32_t *) * p->n_pools);
    p->pool_n = (uint32_t *)malloc(4 * (size_t)p->n_pools);
    for (uint32_t i = 0; i < p->n_pools; ++i) {
        if (fread(&p->pool_n[i], 4, 1, f) != 1) { fclose(f); return 0; }
        p->pool[i] = (uint32_t *)malloc(4 * (size_t)p->pool_n[i]);
        if (fread(p->pool[i], 4, p->pool_n[i], f) != p->pool_n[i]) {
            fclose(f); return 0;
        }
    }
    if (fread(&p->n_adj, 4, 1, f) != 1) { fclose(f); return 0; }
    p->adj_l = (uint32_t *)malloc(4 * (size_t)p->n_adj);
    p->adj_r = (uint32_t *)malloc(4 * (size_t)p->n_adj);
    for (uint32_t i = 0; i < p->n_adj; ++i) {
        if (fread(&p->adj_l[i], 4, 1, f) != 1) { fclose(f); return 0; }
        if (fread(&p->adj_r[i], 4, 1, f) != 1) { fclose(f); return 0; }
    }
    fclose(f);
    return 1;
}

int main(int argc, char **argv)
{
    if (argc < 5) {
        fprintf(stderr, "usage: %s <vin> <vdb> <keys> <out.chunk> "
                        "[pools.bin]\n", argv[0]);
        return 2;
    }
    size_t vn = 0, dn = 0;
    uint8_t *vin = slurp_xor(argv[1], &vn);
    uint8_t *vdb = slurp_xor(argv[2], &dn);
    if (!vin || !vdb) { fprintf(stderr, "read failed\n"); return 1; }

    uint32_t usz = 0, isz = 0, dsz = 0, vsz = 0;
    const uint8_t *unit = find_chunk(vin, vn, 12, "unit", &usz);
    const uint8_t *indx = find_chunk(vdb, dn, 12, "indx", &isz);
    const uint8_t *data = find_chunk(vdb, dn, 12, "data", &dsz);
    if (!unit || !indx || !data) { fprintf(stderr, "bad vin/vdb\n"); return 1; }
    const uint8_t *uv = find_chunk(unit, usz, 0, "vers", &vsz);
    uint32_t udsz = 0;
    const uint8_t *ud = find_chunk(unit, usz, 0, "data", &udsz);
    uint32_t ver = rd32(uv);
    uint32_t stride = (ver == 100008) ? 30 : 29;
    uint32_t n_units = udsz / stride;

    /* indx: u32 count, then {u32 off, u16 nlen, name}.
     *
     * ⚠ THE TRAILING SENTINEL IS NOT GUARANTEED. tom, jill and every
     * vb_build1 voice end the list with a nameless entry whose offset is the
     * end of `data`, so `rec_off[fi + 1]` is a valid limit for every real
     * recording. A vb_compact-ed VDB does NOT carry it, and reading one entry
     * past the array gave a garbage limit and a segfault with no output at
     * all (crsmara2s, exit 5). The ENGINE never needed the sentinel --
     * vdb_loader.c:202 bounds a span by `data_n`, the whole chunk -- so the
     * VDB is fine and the assumption was the tool's. One extra slot, and
     * every limit clamped to `dsz`. */
    uint32_t n_indx = rd32(indx);
    uint32_t *rec_off = (uint32_t *)malloc(((size_t)n_indx + 1) * 4);
    {
        size_t p = 4;
        for (uint32_t i = 0; i < n_indx; ++i) {
            rec_off[i] = rd32(indx + p); p += 4;
            uint16_t nl = rd16(indx + p); p += 2 + nl;
        }
        rec_off[n_indx] = dsz;
    }
    printf("units %u  recordings %u  data %u B\n", n_units, n_indx - 1, dsz);

    FILE *kf = fopen(argv[3], "rb");
    if (!kf) { fprintf(stderr, "no keys file\n"); return 1; }
    uint32_t *key = (uint32_t *)malloc((size_t)n_units * 4);
    if (fread(key, 4, n_units, kf) != n_units) {
        fprintf(stderr, "keys file short\n"); return 1;
    }
    fclose(kf);

    /* Boundary features: head = frame at the unit start, tail = frame ending
     * at the unit end. A join glues some unit's tail to another's head. */
    double t0 = wall();
    float *head = (float *)malloc((size_t)n_units * NBAND * sizeof(float));
    float *tail = (float *)malloc((size_t)n_units * NBAND * sizeof(float));
    float *head_e = (float *)malloc((size_t)n_units * sizeof(float));
    float *tail_e = (float *)malloc((size_t)n_units * sizeof(float));
    int16_t buf[WIN];
    for (uint32_t u = 0; u < n_units; ++u) {
        const uint8_t *p = ud + (size_t)u * stride;
        uint32_t fi = rd16(p + 4), lp = rd16(p + 6), dl = rd16(p + 0x0A);
        if (fi >= n_indx) continue;
        size_t base = rec_off[fi], lim = rec_off[fi + 1];
        if (lim > dsz) lim = dsz;
        if (base > lim) base = lim;
        size_t s0 = base + (size_t)lp * 8;
        size_t s1 = s0 + (size_t)dl * 8;
        if (s1 > lim) s1 = lim;
        int n0 = 0;
        for (int i = 0; i < WIN && s0 + i < lim; ++i) buf[n0++] = ulaw2lin(data[s0 + i]);
        head_e[u] = frame_feat(buf, n0 ? n0 : 1, head + (size_t)u * NBAND);
        int n1 = 0;
        size_t st = (s1 > (size_t)WIN) ? s1 - WIN : base;
        for (int i = 0; i < WIN && st + i < lim; ++i) buf[n1++] = ulaw2lin(data[st + i]);
        tail_e[u] = frame_feat(buf, n1 ? n1 : 1, tail + (size_t)u * NBAND);
    }
    {
        uint32_t sil = 0;
        for (uint32_t u = 0; u < n_units; ++u)
            if (head_e[u] < SIL_NRG || tail_e[u] < SIL_NRG) ++sil;
        printf("  boundary frames below the silence floor: %u units (%.1f%%)\n",
               sil, 100.0 * sil / (n_units ? n_units : 1));
    }
    printf("  features in %.1fs\n", wall() - t0);

    /* Bucket units by their own (centre, right); r wants (left, centre).
     *
     * ⚠ COMPARE PHONES, NOT KEY COMPONENTS. Every component of a prsl key is
     * `phone * 2 + side` and all five take the CENTRE's side, so matching the
     * components verbatim silently also demands l.side == r.side. The join
     * that actually occurs is R half (side 1) -> L half (side 0), which can
     * never satisfy that: it produced a whitelist of 3.6M pairs that the DP
     * hit ZERO times in 4,769 joins, every one of them falling through to
     * MISSING_JOIN_COST. Shift the side bit out of each component. */
    t0 = wall();
    uint32_t *bkey = (uint32_t *)malloc((size_t)n_units * 4);
    for (uint32_t u = 0; u < n_units; ++u)
        bkey[u] = (((key[u] / 100) % 100) >> 1) * 100 + ((key[u] % 100) >> 1);
    uint32_t NB = 100 * 100;
    uint32_t *cnt = (uint32_t *)calloc(NB + 1, 4);
    for (uint32_t u = 0; u < n_units; ++u) cnt[bkey[u]]++;
    uint32_t *bstart = (uint32_t *)malloc((size_t)(NB + 1) * 4);
    uint32_t acc = 0;
    for (uint32_t b = 0; b <= NB; ++b) { bstart[b] = acc; if (b < NB) acc += cnt[b]; }
    uint32_t *fill = (uint32_t *)calloc(NB, 4);
    uint32_t *bucket = (uint32_t *)malloc((size_t)n_units * 4);
    for (uint32_t u = 0; u < n_units; ++u)
        bucket[bstart[bkey[u]] + fill[bkey[u]]++] = u;

    /* Pool mode: invert the adjacency so each right unit names the LEFT POOLS
     * it can be reached from. Built as CSR because a right unit appears in
     * many adjacencies and the lists are wildly uneven. */
    pools_t P;
    uint32_t *inv_start = NULL, *inv = NULL, *seen = NULL;
    int pool_mode = 0;
    if (argc > 5) {
        if (!load_pools(argv[5], &P)) return 1;
        pool_mode = 1;
        uint32_t *cnt2 = (uint32_t *)calloc((size_t)n_units + 1, 4);
        for (uint32_t a = 0; a < P.n_adj; ++a) {
            uint32_t R = P.adj_r[a];
            for (uint32_t j = 0; j < P.pool_n[R]; ++j)
                if (P.pool[R][j] < n_units) cnt2[P.pool[R][j]]++;
        }
        inv_start = (uint32_t *)malloc(4 * ((size_t)n_units + 1));
        uint32_t acc2 = 0;
        for (uint32_t u = 0; u <= n_units; ++u) {
            inv_start[u] = acc2;
            if (u < n_units) acc2 += cnt2[u];
        }
        inv = (uint32_t *)malloc(4 * (size_t)acc2);
        uint32_t *fill2 = (uint32_t *)calloc((size_t)n_units, 4);
        for (uint32_t a = 0; a < P.n_adj; ++a) {
            uint32_t R = P.adj_r[a], L = P.adj_l[a];
            for (uint32_t j = 0; j < P.pool_n[R]; ++j) {
                uint32_t r = P.pool[R][j];
                if (r < n_units) inv[inv_start[r] + fill2[r]++] = L;
            }
        }
        free(cnt2); free(fill2);
        seen = (uint32_t *)calloc((size_t)n_units, 4);
        printf("  pools: %u pools, %u adjacencies, %u inverted entries\n",
               P.n_pools, P.n_adj, acc2);
    }

    int kbest = KBEST_DEF;
    {
        const char *e = getenv("VB_KBEST");
        if (e && *e) {
            kbest = atoi(e);
            if (kbest < 1) kbest = 1;
            if (kbest > KBEST_MAX) kbest = KBEST_MAX;
        }
    }
    double nrg_w = NRG_W_DEF;
    {
        const char *e = getenv("VB_WNRG");
        if (e && *e) nrg_w = atof(e);
        if (nrg_w < 0.0) nrg_w = 0.0;
    }
    int adjbest = 0;
    {
        const char *e = getenv("VB_ADJBEST");
        if (e && *e) adjbest = atoi(e);
        if (adjbest < 0) adjbest = 0;
        if (adjbest > ADJBEST_MAX) adjbest = ADJBEST_MAX;
    }
    int nthr = 1;
#ifdef _OPENMP
    nthr = omp_get_max_threads();
#endif
    printf("  KBEST %d, ADJBEST %d, energy weight %.3f, %d threads\n",
           kbest, adjbest, nrg_w, nthr);

    /* ⭐⭐ PER-ADJACENCY, NOT PER-UNIT. THIS IS THE WHOLE POINT OF THE MODE.
     *
     * Per-right-unit KBEST asks "what are r's ten best partners anywhere",
     * and that is not the question the DP asks. The DP is at a specific pair
     * of slots with a specific pair of POOLS, and it needs ONE cheap pair
     * inside that cross product; a miss costs a flat 1000, so with nothing
     * whitelisted in reach it falls back to target cost alone and the seam
     * lands wherever. Measured on crsmara2fw (enumerated pools, KBEST 10):
     * 2.14M pairs and the DP still hit them on only 131 of 1,812 prose
     * splices -- 92.8% miss -- because r's ten globally-best lefts are
     * almost never in the left slot's own pool.
     *
     * So spend the budget where the question is: the best ADJBEST pairs of
     * each adjacency. 598,509 adjacencies at 3 apiece is 1.8M pairs, the same
     * order as the vendors ship, and every adjacency is covered by
     * construction.
     *
     * ⚠ The same pair wins for many adjacencies, so the output MUST be
     * deduplicated -- vb_hash_pack maps (l, r) to one cell and a duplicate
     * would silently overwrite with whichever copy came last. */
    if (adjbest > 0) {
        if (!pool_mode) {
            fprintf(stderr, "VB_ADJBEST needs pools.bin\n");
            return 1;
        }
        t0 = wall();
        pair_t *aslot = (pair_t *)malloc(sizeof(pair_t)
                                         * (size_t)P.n_adj * adjbest);
        uint32_t *aslot_n = (uint32_t *)calloc((size_t)P.n_adj, 4);
        if (!aslot || !aslot_n) { fprintf(stderr, "oom\n"); return 1; }
        unsigned long long ops = 0;
#ifdef _OPENMP
#pragma omp parallel for schedule(dynamic, 64) reduction(+:ops)
#endif
        for (long aa = 0; aa < (long)P.n_adj; ++aa) {
            uint32_t Lp = P.adj_l[aa], Rp = P.adj_r[aa];
            double bd2[ADJBEST_MAX];
            uint32_t bl[ADJBEST_MAX], br[ADJBEST_MAX];
            int k2 = 0;
            for (uint32_t jr = 0; jr < P.pool_n[Rp]; ++jr) {
                uint32_t r = P.pool[Rp][jr];
                if (r >= n_units) continue;
                const float *b = head + (size_t)r * NBAND;
                const double be = head_e[r];
                for (uint32_t jl = 0; jl < P.pool_n[Lp]; ++jl) {
                    uint32_t l = P.pool[Lp][jl];
                    if (l >= n_units || l == r) continue;
                    ++ops;
                    const float *a2 = tail + (size_t)l * NBAND;
                    double d = 0.0;
                    for (int c = 0; c < NBAND; ++c) {
                        double t = a2[c] - b[c];
                        d += t * t;
                    }
                    double te = tail_e[l] - be;
                    d += nrg_w * te * te;
                    if (k2 < adjbest) {
                        int i = k2++;
                        bd2[i] = d; bl[i] = l; br[i] = r;
                        while (i) {
                            int par = (i - 1) >> 1;
                            if (bd2[par] >= bd2[i]) break;
                            double td = bd2[par]; bd2[par] = bd2[i]; bd2[i] = td;
                            uint32_t t1 = bl[par]; bl[par] = bl[i]; bl[i] = t1;
                            uint32_t t2 = br[par]; br[par] = br[i]; br[i] = t2;
                            i = par;
                        }
                    } else if (d < bd2[0]) {
                        bd2[0] = d; bl[0] = l; br[0] = r;
                        int i = 0;
                        for (;;) {
                            int c1 = 2 * i + 1, c2 = c1 + 1, big = i;
                            if (c1 < k2 && bd2[c1] > bd2[big]) big = c1;
                            if (c2 < k2 && bd2[c2] > bd2[big]) big = c2;
                            if (big == i) break;
                            double td = bd2[big]; bd2[big] = bd2[i]; bd2[i] = td;
                            uint32_t t1 = bl[big]; bl[big] = bl[i]; bl[i] = t1;
                            uint32_t t2 = br[big]; br[big] = br[i]; br[i] = t2;
                            i = big;
                        }
                    }
                }
            }
            pair_t *dst = aslot + (size_t)aa * adjbest;
            for (int c = 0; c < k2; ++c) {
                dst[c].l = bl[c]; dst[c].r = br[c];
                dst[c].cost = (float)sqrt(bd2[c]);
            }
            aslot_n[aa] = (uint32_t)k2;
        }
        size_t np = 0;
        for (uint32_t aa = 0; aa < P.n_adj; ++aa) {
            pair_t *src2 = aslot + (size_t)aa * adjbest;
            for (uint32_t c = 0; c < aslot_n[aa]; ++c) aslot[np++] = src2[c];
        }
        free(aslot_n);
        printf("  %zu pairs from %llu evaluations in %.1fs\n",
               np, ops, wall() - t0);
        np = dedup_pairs(aslot, np);
        printf("  deduplicated to %zu distinct (l, r)\n", np);
        scale_and_write(aslot, np, n_units, argv[4]);
        return 0;
    }

    /* ⚠ THREE THINGS MADE THIS SLOW, AND NONE OF THEM WERE C.
     *
     *  1. sqrt() per candidate -- 186M of them. Ordering by distance is the
     *     same as ordering by its square, so the root belongs only on the
     *     survivors: kbest per unit instead of once per candidate.
     *  2. The keep-best buffer rescanned all k entries to find its worst on
     *     EVERY candidate once full. That is O(n*k): 2.2G comparisons at
     *     k=12 and 9G at k=48, which is what turned a 5s run into a stall.
     *     A bounded max-heap makes it O(n log k).
     *  3. It ran on one core. The r loop is independent per right unit, so
     *     the only thing preventing 24 of them was the shared `n_pair`
     *     cursor -- fixed by writing each unit into its own kbest-wide slot
     *     and compacting afterwards.
     *
     * `seen` also has to become per-thread; one shared stamp array would let
     * threads cancel each other's dedup silently. */
    pair_t *slot = (pair_t *)malloc(sizeof(pair_t) * (size_t)n_units * kbest);
    uint32_t *slot_n = (uint32_t *)calloc((size_t)n_units, 4);
    if (!slot || !slot_n) { fprintf(stderr, "oom\n"); return 1; }
    unsigned long long considered = 0;
    free(seen);
    seen = NULL;

#ifdef _OPENMP
#pragma omp parallel reduction(+:considered)
#endif
    {
        double bd[KBEST_MAX];
        uint32_t bi[KBEST_MAX];
        /* Degenerate partners are kept in their OWN tiny heap rather than
         * being allowed to fill `bd`: a max-heap keeps the k SMALLEST, so
         * ten exact zeros are unbeatable and evict every real candidate. */
        double zd[ZERO_KEEP] = { 0.0 };
        uint32_t zi[ZERO_KEEP] = { 0 };
        uint32_t *my_seen = pool_mode
            ? (uint32_t *)calloc((size_t)n_units, 4) : NULL;
#ifdef _OPENMP
#pragma omp for schedule(dynamic, 256)
#endif
        for (long rr = 0; rr < (long)n_units; ++rr) {
            uint32_t r = (uint32_t)rr;
            uint32_t s, e;
            if (pool_mode) { s = inv_start[r]; e = inv_start[r + 1]; }
            else {
                uint32_t want = ((key[r] / 10000) >> 1) * 100
                              + (((key[r] / 100) % 100) >> 1);
                if (want >= NB) continue;
                s = bstart[want]; e = s + cnt[want];
            }
            const float *b = head + (size_t)r * NBAND;
            const double be = head_e[r];
            int k = 0, nz = 0;
            for (uint32_t j = s; j < e; ++j) {
              uint32_t jn = 1, jj;
              const uint32_t *src = &bucket[j];
              if (pool_mode) { jn = P.pool_n[inv[j]]; src = P.pool[inv[j]]; }
              for (jj = 0; jj < jn; ++jj) {
                uint32_t l = src[jj];
                if (l == r || l >= n_units) continue;
                /* A left unit reachable through several adjacencies must be
                 * costed once, or it can occupy kbest more than once. */
                if (pool_mode) {
                    if (my_seen[l] == r + 1) continue;
                    my_seen[l] = r + 1;
                }
                ++considered;
                const float *a = tail + (size_t)l * NBAND;
                double d = 0.0;
                for (int c = 0; c < NBAND; ++c) {
                    double t = a[c] - b[c];
                    d += t * t;                 /* squared; root comes later */
                }
                /* The step in overall level, which mean removal deleted. */
                double te = tail_e[l] - be;
                d += nrg_w * te * te;
                if (d < ZERO_EPS2) {
                    /* Keep at most ZERO_KEEP of these, and never in `bd`. */
                    if (nz < ZERO_KEEP) { zd[nz] = d; zi[nz] = l; ++nz; }
                    continue;
                }
                if (k < kbest) {                /* build the max-heap */
                    int i = k++;
                    bd[i] = d; bi[i] = l;
                    while (i) {
                        int par = (i - 1) >> 1;
                        if (bd[par] >= bd[i]) break;
                        double td = bd[par]; bd[par] = bd[i]; bd[i] = td;
                        uint32_t ti = bi[par]; bi[par] = bi[i]; bi[i] = ti;
                        i = par;
                    }
                } else if (d < bd[0]) {         /* beat the worst, sift down */
                    bd[0] = d; bi[0] = l;
                    int i = 0;
                    for (;;) {
                        int c1 = 2 * i + 1, c2 = c1 + 1, big = i;
                        if (c1 < k && bd[c1] > bd[big]) big = c1;
                        if (c2 < k && bd[c2] > bd[big]) big = c2;
                        if (big == i) break;
                        double td = bd[big]; bd[big] = bd[i]; bd[i] = td;
                        uint32_t ti = bi[big]; bi[big] = bi[i]; bi[i] = ti;
                        i = big;
                    }
                }
              }
            }
            pair_t *dst = slot + (size_t)r * kbest;
            int w = 0;
            for (int c = 0; c < nz && w < kbest; ++c, ++w) {
                dst[w].l = zi[c];
                dst[w].r = r;
                dst[w].cost = (float)sqrt(zd[c]);
            }
            for (int c = 0; c < k && w < kbest; ++c, ++w) {
                dst[w].l = bi[c];
                dst[w].r = r;
                dst[w].cost = (float)sqrt(bd[c]);
            }
            slot_n[r] = (uint32_t)w;
        }
        free(my_seen);
    }

    pair_t *pairs = slot;
    size_t n_pair = 0;
    for (uint32_t r = 0; r < n_units; ++r) {
        pair_t *src2 = slot + (size_t)r * kbest;
        for (uint32_t c = 0; c < slot_n[r]; ++c) pairs[n_pair++] = src2[c];
    }
    free(slot_n);
    printf("  %zu pairs from %llu candidate evaluations in %.1fs\n",
           n_pair, considered, wall() - t0);
    return scale_and_write(pairs, n_pair, n_units, argv[4]);
}
