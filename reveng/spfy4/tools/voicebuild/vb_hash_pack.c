/* vb_hash_pack -- decode and re-pack a VIN's `hash` chunk.
 *
 * The hash chunk is the engine's WHITELIST of permitted joins: a miss costs
 * MISSING_JOIN_COST (1000.0), so anything absent is effectively forbidden.
 * Writing one for a new voice therefore needs a packer, and a packer is only
 * trustworthy if it can reproduce a shipped chunk's every answer.
 *
 * Layout (spfy/src/usel/hash.c):
 *   head : u32 n_rows, u32 n_cells
 *   rows : n_rows * u32
 *   cell : n_cells * u32 cells_A  THEN  n_cells * u32 cells_B (f32 cost)
 *   lookup(l, r): idx = rows[r] + l; hit iff cells_A[idx] == r
 *
 * Blocks OVERLAP in `cells` -- cells_A is the validator -- so this is sparse
 * table (row displacement) packing. Tom: 1.6M pairs over 160k rows at 67%
 * density, and a row's left-ids can span 150k, which is why probing one
 * displacement at a time does not terminate in any useful time. The bitset
 * scan below is the whole reason this is C.
 *
 * Build: build_hash_pack.bat      Run: vb_hash_pack <voice.vin> [max_rows]
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <time.h>
#include <math.h>

#define XOR_KEY 0xCE

static uint32_t rd32(const uint8_t *p)
{
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8)
         | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

/* Find a top-level chunk in a RIFF body that starts at `start`. */
static const uint8_t *find_chunk(const uint8_t *buf, size_t n, size_t start,
                                 const char *tag, uint32_t *out_size)
{
    size_t p = start;
    while (p + 8 <= n) {
        uint32_t sz = rd32(buf + p + 4);
        if (memcmp(buf + p, tag, 4) == 0) {
            *out_size = sz;
            return buf + p + 8;
        }
        p += 8 + sz + (sz & 1);
    }
    return NULL;
}

typedef struct { uint32_t l, r, cost; } pair_t;
#define GET(i) ((bits[(i) >> 6] >> ((i) & 63)) & 1u)
#define SET(i) (bits[(i) >> 6] |= 1ull << ((i) & 63))

/* File scope, not a nested function: GCC's nested functions need an
 * executable stack and are not portable to MSVC. */
static uint32_t *g_start, *g_cnt;
static pair_t   *g_sorted;

/* Order a row's pairs by left id.
 *
 * ⚠ This replaces an INSERTION SORT that ran per row. It is invisible while
 * KBEST is 12 (144 steps a row) and quadratic the moment the cap is raised:
 * 2.3k steps a row at 48 and 65k at 256, times ~348k rows -- 800M and 22G
 * respectively. Raising KBEST is supposed to be a one-variable experiment,
 * and an O(k^2) stage hidden downstream is what stopped it being one. */
static int cmp_by_left(const void *A, const void *B)
{
    uint32_t a = ((const pair_t *)A)->l, b = ((const pair_t *)B)->l;
    return a < b ? -1 : (a > b ? 1 : 0);
}

static int cmp_span_desc(const void *A, const void *B)
{
    uint32_t a = *(const uint32_t *)A, b = *(const uint32_t *)B;
    uint32_t sa = g_sorted[g_start[a] + g_cnt[a] - 1].l - g_sorted[g_start[a]].l;
    uint32_t sb = g_sorted[g_start[b] + g_cnt[b] - 1].l - g_sorted[g_start[b]].l;
    return (sa < sb) - (sa > sb);
}

static void put32(FILE *f, uint32_t v)
{
    uint8_t b[4] = { v & 0xFF, (v >> 8) & 0xFF, (v >> 16) & 0xFF, v >> 24 };
    fwrite(b, 1, 4, f);
}

/* Group, order widest-span-first, row-displacement pack, verify, and (when
 * `out` is given) emit the head/rows/cell sub-chunks. */
static int pack_and_write(pair_t *ps, size_t n_pair, uint32_t n_units,
                          const char *out)
{
    uint32_t *cnt = (uint32_t *)calloc(n_units + 1, 4);
    for (size_t i = 0; i < n_pair; ++i) cnt[ps[i].r]++;
    uint32_t *start = (uint32_t *)malloc((size_t)(n_units + 1) * 4);
    uint32_t acc = 0;
    for (uint32_t r = 0; r <= n_units; ++r) {
        start[r] = acc; if (r < n_units) acc += cnt[r];
    }
    uint32_t *fill = (uint32_t *)calloc(n_units, 4);
    pair_t *sorted = (pair_t *)malloc(sizeof(pair_t) * n_pair);
    for (size_t i = 0; i < n_pair; ++i)
        sorted[start[ps[i].r] + fill[ps[i].r]++] = ps[i];
    for (uint32_t r = 0; r < n_units; ++r) {
        uint32_t s = start[r], e = start[r] + cnt[r];
        if (e > s + 1) qsort(sorted + s, e - s, sizeof(pair_t), cmp_by_left);
    }
    uint32_t *order = (uint32_t *)malloc((size_t)n_units * 4);
    uint32_t n_ord = 0;
    for (uint32_t r = 0; r < n_units; ++r) if (cnt[r]) order[n_ord++] = r;
    g_start = start; g_cnt = cnt; g_sorted = sorted;
    qsort(order, n_ord, 4, cmp_span_desc);

    size_t soft = n_pair * 2 + n_units + (1u << 20);
    size_t cap  = soft * 4;
    uint64_t *bits = (uint64_t *)calloc((cap >> 6) + 2, 8);
    uint32_t *outA = (uint32_t *)calloc(cap, 4);
    uint32_t *outB = (uint32_t *)calloc(cap, 4);
    uint32_t *rowout = (uint32_t *)calloc(n_units, 4);
    if (!bits || !outA || !outB) { fprintf(stderr, "oom\n"); return 1; }

    clock_t t0 = clock();
    size_t probe = 0, high = 0;
    /* ⚠ FEASIBILITY, NOT PATIENCE. A row of k cells fits at a candidate offset
     * only if all k land free, so at table density d the chance is (1-d)^k and
     * the expected number of offsets tried is (1-d)^-k. That is ~550 at k=12,
     * d=0.42 -- and ~7e11 at k=48. Raising KBEST does not make this slow, it
     * makes it unreachable, and no amount of C changes the exponent. It is
     * very likely why every shipped voice carries ~10 pairs per unit.
     * So: count the work, report it, and stop with the reason rather than
     * appearing to hang. */
    unsigned long long tries = 0;
    const unsigned long long TRY_BUDGET = 400000000ull;
    for (uint32_t oi = 0; oi < n_ord; ++oi) {
        uint32_t r = order[oi];
        const pair_t *pr = sorted + start[r];
        uint32_t k = cnt[r], lo = pr[0].l, span = pr[k - 1].l - lo;
        size_t s = probe < lo ? lo : probe;
        for (;;) {
            if (s + span + 1 >= cap) { fprintf(stderr, "table exhausted\n"); return 1; }
            ++tries;
            if (tries > TRY_BUDGET) {
                double mk = (double)n_pair / (double)(n_ord ? n_ord : 1);
                double d = (double)n_pair / (double)(high ? high : 1);
                fprintf(stderr,
                    "\nrow displacement gave up after %llu placement attempts "
                    "at row %u/%u.\n"
                    "  mean row width %.1f cells, density so far %.1f%%\n"
                    "  a row fits with probability (1-d)^k = %.3g, so it "
                    "expects ~%.3g tries\n"
                    "  THIS IS THE FORMAT, NOT THE CODE: lower KBEST (vendors "
                    "ship ~10/unit),\n"
                    "  or spend the slots you have on better-chosen pairs.\n",
                    tries, oi, n_ord, mk, 100.0 * d,
                    pow(1.0 - d, mk), pow(1.0 - d, -mk));
                return 3;
            }
            uint32_t j = 0;
            for (; j < k; ++j) if (GET(s + (pr[j].l - lo))) break;
            if (j == k) break;
            ++s;
            while (s < cap && GET(s)) ++s;
        }
        for (uint32_t j = 0; j < k; ++j) {
            size_t i = s + (pr[j].l - lo);
            SET(i); outA[i] = r; memcpy(&outB[i], &pr[j].cost, 4);
        }
        rowout[r] = (uint32_t)(s - lo);
        if (s + span + 1 > high) high = s + span + 1;
        probe = s + 1;
        if (probe > soft) probe = 0;
        while (probe < cap && GET(probe)) ++probe;
    }
    printf("  packed %u rows in %.2fs, n_cells %zu, density %.1f%%\n",
           n_ord, (double)(clock() - t0) / CLOCKS_PER_SEC, high,
           100.0 * (double)n_pair / (double)(high ? high : 1));

    size_t bad = 0;
    for (uint32_t oi = 0; oi < n_ord; ++oi) {
        uint32_t r = order[oi];
        const pair_t *pr = sorted + start[r];
        for (uint32_t j = 0; j < cnt[r]; ++j) {
            size_t idx = (size_t)rowout[r] + pr[j].l;
            uint32_t want; memcpy(&want, &pr[j].cost, 4);
            if (idx >= high || outA[idx] != r || outB[idx] != want) ++bad;
        }
    }
    printf("  verify: %zu pairs, %zu wrong -> %s\n", n_pair, bad,
           bad ? "FAIL" : "OK");
    if (bad) return 1;

    /* ⚠ THE ENGINE PROBES PAST THE LAST STORED CELL, AND WE DID NOT PAD FOR
     * IT. The lookup is `idx = rows[r] + l` with l the LEFT unit id, so a row
     * placed at displacement d is read at d .. d + n_units - 1 -- whether or
     * not anything was ever stored up there. Sizing `cell` to the highest
     * WRITTEN cell leaves the tail of every high row pointing outside the
     * array.
     *
     * Both vendors pad: tom's furthest probe lands 522,611 cells inside his
     * array and jill's 375,059, with ZERO rows able to run off either. Ours
     * had 14,673 rows (4.25%) reaching up to 345,421 entries past the end,
     * and the real 3.0.5 died inside the Viterbi -- reproducibly, only on
     * phrases whose selected pairs happened to probe one of those rows, which
     * is why it looked data-dependent and why our own bounds-checked reader
     * never saw it.
     *
     * Pad with 0xFFFFFFFF, NOT zero: cells_A is the validator (`hit iff
     * cells_A[idx] == r`) and calloc'd zeros would read as a hit for row 0. */
    {
        size_t max_disp = 0;
        for (uint32_t r = 0; r < n_units; ++r)
            if ((size_t)rowout[r] > max_disp) max_disp = rowout[r];
        size_t need = max_disp + n_units;
        if (need > cap) need = cap;
        if (high < need) {
            for (size_t i = high; i < need; ++i) outA[i] = 0xFFFFFFFFu;
            printf("  probe padding: %zu -> %zu cells "
                   "(max displacement %zu + %u units)\n",
                   high, need, max_disp, n_units);
            high = need;
        }
    }

    if (out) {
        FILE *f = fopen(out, "wb");
        if (!f) { perror("out"); return 1; }
        fwrite("head", 1, 4, f); put32(f, 8);
        put32(f, n_units); put32(f, (uint32_t)high);
        fwrite("rows", 1, 4, f); put32(f, n_units * 4);
        for (uint32_t r = 0; r < n_units; ++r) put32(f, rowout[r]);
        fwrite("cell", 1, 4, f); put32(f, (uint32_t)high * 8);
        for (size_t i = 0; i < high; ++i) put32(f, outA[i]);
        for (size_t i = 0; i < high; ++i) put32(f, outB[i]);
        fclose(f);
        printf("  wrote chunk to %s\n", out);
    }
    return 0;
}

int main(int argc, char **argv)
{
    if (argc < 2) {
        fprintf(stderr,
                "usage: %s <voice.vin> [max_rows]\n"
                "       %s --pairs <pairs.bin> <out.chunk>\n",
                argv[0], argv[0]);
        return 2;
    }

    /* --pairs mode: pack costs produced by vb_hash_cost and emit the chunk. */
    if (strcmp(argv[1], "--pairs") == 0) {
        if (argc < 4) { fprintf(stderr, "need <pairs.bin> <out.chunk>\n"); return 2; }
        FILE *pf = fopen(argv[2], "rb");
        if (!pf) { perror("pairs"); return 1; }
        uint32_t hdr[2];
        if (fread(hdr, 4, 2, pf) != 2) { fprintf(stderr, "short header\n"); return 1; }
        uint32_t n_units = hdr[0], n_pair = hdr[1];
        struct { uint32_t l, r; float cost; } *in =
            malloc((size_t)n_pair * 12);
        if (fread(in, 12, n_pair, pf) != n_pair) {
            fprintf(stderr, "short pairs\n"); return 1;
        }
        fclose(pf);
        pair_t *ps = (pair_t *)malloc(sizeof(pair_t) * n_pair);
        for (uint32_t i = 0; i < n_pair; ++i) {
            ps[i].l = in[i].l; ps[i].r = in[i].r;
            memcpy(&ps[i].cost, &in[i].cost, 4);
        }
        printf("pairs %u over %u units\n", n_pair, n_units);
        return pack_and_write(ps, n_pair, n_units, argv[3]);
    }

    long max_rows = (argc > 2) ? atol(argv[2]) : 0;

    FILE *f = fopen(argv[1], "rb");
    if (!f) { perror("open"); return 1; }
    fseek(f, 0, SEEK_END);
    long fsz = ftell(f);
    fseek(f, 0, SEEK_SET);
    uint8_t *buf = (uint8_t *)malloc((size_t)fsz);
    if (!buf || fread(buf, 1, (size_t)fsz, f) != (size_t)fsz) {
        fprintf(stderr, "read failed\n"); return 1;
    }
    fclose(f);
    for (long i = 0; i < fsz; ++i) buf[i] ^= XOR_KEY;

    uint32_t hsz = 0, usz = 0;
    const uint8_t *hash = find_chunk(buf, (size_t)fsz, 12, "hash", &hsz);
    const uint8_t *unit = find_chunk(buf, (size_t)fsz, 12, "unit", &usz);
    if (!hash || !unit) { fprintf(stderr, "no hash/unit chunk\n"); return 1; }

    uint32_t vsz = 0, dsz = 0;
    const uint8_t *uvers = find_chunk(unit, hsz ? usz : usz, 0, "vers", &vsz);
    const uint8_t *udata = find_chunk(unit, usz, 0, "data", &dsz);
    if (!uvers || !udata) { fprintf(stderr, "no unit/vers|data\n"); return 1; }
    uint32_t ver = rd32(uvers);
    uint32_t stride = (ver == 100008) ? 30 : (ver == 100006) ? 29
                    : (ver == 100005) ? 24 : (ver == 100007) ? 25 : 23;
    uint32_t n_units = dsz / stride;

    uint32_t hd = 0, rw = 0, cl = 0;
    const uint8_t *head = find_chunk(hash, hsz, 0, "head", &hd);
    const uint8_t *rows = find_chunk(hash, hsz, 0, "rows", &rw);
    const uint8_t *cell = find_chunk(hash, hsz, 0, "cell", &cl);
    if (!head || !rows || !cell) { fprintf(stderr, "bad hash chunk\n"); return 1; }
    uint32_t n_rows = rd32(head), n_cells = rd32(head + 4);
    printf("%s: unit v%u stride %u  n_units %u\n", argv[1], ver, stride, n_units);
    printf("  hash n_rows %u  n_cells %u  chunk %u B\n", n_rows, n_cells, hsz);

    /* ---- decode: one pass over cells, inverted ---- */
    clock_t t0 = clock();
    uint32_t lim = n_rows < n_units ? n_rows : n_units;
    pair_t *pairs = (pair_t *)malloc(sizeof(pair_t) * n_cells);
    size_t n_pair = 0;
    for (uint32_t i = 0; i < n_cells; ++i) {
        uint32_t r = rd32(cell + (size_t)i * 4);
        if (r >= lim) continue;
        uint32_t base = rd32(rows + (size_t)r * 4);
        if (base > i) continue;
        uint32_t l = i - base;
        if (l >= n_units) continue;
        pairs[n_pair].l = l;
        pairs[n_pair].r = r;
        pairs[n_pair].cost = rd32(cell + ((size_t)n_cells + i) * 4);
        ++n_pair;
    }
    printf("  decoded %zu pairs in %.2fs\n", n_pair,
           (double)(clock() - t0) / CLOCKS_PER_SEC);

    /* ---- group by row ---- */
    uint32_t *cnt = (uint32_t *)calloc(n_units + 1, 4);
    for (size_t i = 0; i < n_pair; ++i) cnt[pairs[i].r]++;
    uint32_t *start = (uint32_t *)malloc((size_t)(n_units + 1) * 4);
    uint32_t acc = 0;
    for (uint32_t r = 0; r <= n_units; ++r) { start[r] = acc; if (r < n_units) acc += cnt[r]; }
    uint32_t *fill = (uint32_t *)calloc(n_units, 4);
    pair_t *sorted = (pair_t *)malloc(sizeof(pair_t) * n_pair);
    for (size_t i = 0; i < n_pair; ++i) {
        uint32_t r = pairs[i].r;
        sorted[start[r] + fill[r]++] = pairs[i];
    }
    /* left-ids ascending within each row (insertion; rows are ~10 long) */
    for (uint32_t r = 0; r < n_units; ++r) {
        uint32_t s = start[r], e = start[r] + cnt[r];
        if (e > s + 1) qsort(sorted + s, e - s, sizeof(pair_t), cmp_by_left);
    }

    /* ---- order rows widest-span first ---- */
    uint32_t *order = (uint32_t *)malloc((size_t)n_units * 4);
    uint32_t n_ord = 0;
    for (uint32_t r = 0; r < n_units; ++r) if (cnt[r]) order[n_ord++] = r;
    g_start = start; g_cnt = cnt; g_sorted = sorted;
    qsort(order, n_ord, 4, cmp_span_desc);
    if (max_rows > 0 && (uint32_t)max_rows < n_ord) n_ord = (uint32_t)max_rows;

    /* ---- pack ---- */
    /* Extent, not occupancy, is what the chunk has to store: it must cover
     * max(rows[r] + max_l). Widest rows go first at low displacements, then a
     * WRAPPING cursor lets the narrow majority backfill the holes they leave
     * instead of pushing the extent out forever. */
    size_t soft = (size_t)n_pair * 2 + n_units + (1u << 20);
    size_t cap = soft * 4;
    uint64_t *bits = (uint64_t *)calloc((cap >> 6) + 2, 8);
    uint32_t *outA = (uint32_t *)calloc(cap, 4);
    uint32_t *outB = (uint32_t *)calloc(cap, 4);
    uint32_t *rowout = (uint32_t *)calloc(n_units, 4);
    if (!bits || !outA || !outB) { fprintf(stderr, "oom\n"); return 1; }



    /* Span profile: placement difficulty is driven by span, not entry count. */
    {
        uint32_t s25 = 0, s50 = 0, s75 = 0, smax = 0;
        uint32_t *sp = (uint32_t *)malloc((size_t)n_ord * 4);
        for (uint32_t i = 0; i < n_ord; ++i) {
            uint32_t r = order[i];
            sp[i] = sorted[start[r] + cnt[r] - 1].l - sorted[start[r]].l;
            if (sp[i] > smax) smax = sp[i];
        }
        /* order[] is already span-descending, so index directly. */
        s25 = sp[n_ord / 4]; s50 = sp[n_ord / 2]; s75 = sp[(3 * n_ord) / 4];
        printf("  span p75 %u  median %u  p25 %u  max %u\n",
               s25, s50, s75, smax);
        free(sp);
    }

    t0 = clock();
    size_t high = 0;
    /* ⚠ A monotonically ADVANCING probe, not a reset to the first free cell.
     * Restarting every row at the front saturates the head of the table --
     * globally the table is ~20% full but the first megabyte is ~100% full,
     * so every later row scans that whole region before it can land. Letting
     * the cursor walk forward keeps occupancy uniform, which is what makes
     * the collision probability per probe small enough to matter. */
    size_t probe = 0;
    unsigned long long probes = 0;
    uint32_t step = n_ord / 20 ? n_ord / 20 : 1;
    for (uint32_t oi = 0; oi < n_ord; ++oi) {
        uint32_t r = order[oi];
        const pair_t *pr = sorted + start[r];
        uint32_t k = cnt[r];
        uint32_t lo = pr[0].l, span = pr[k - 1].l - lo;
        /* rows[r] = s - lo is a uint32 and the engine computes
         * idx = rows[r] + l, so a displacement below `lo` underflows to ~4e9
         * and every lookup for that row lands out of range. Placement must
         * start at or after the row's smallest left-id. */
        size_t s = probe < lo ? lo : probe;
        for (;;) {
            if (s + span + 1 >= cap) { fprintf(stderr, "table exhausted\n"); return 1; }
            ++probes;
            uint32_t j = 0;
            for (; j < k; ++j) if (GET(s + (pr[j].l - lo))) break;
            if (j == k) break;
            ++s;
            while (s < cap && GET(s)) ++s;
        }
        for (uint32_t j = 0; j < k; ++j) {
            size_t i = s + (pr[j].l - lo);
            SET(i); outA[i] = r; outB[i] = pr[j].cost;
        }
        rowout[r] = (uint32_t)(s - lo);
        if (s + span + 1 > high) high = s + span + 1;
        probe = s + 1;
        if (probe > soft) probe = 0;
        while (probe < cap && GET(probe)) ++probe;
        if ((oi % step) == 0) {
            printf("    [%u/%u] cells %zu  probes %llu  %.1fs\n", oi, n_ord,
                   high, probes, (double)(clock() - t0) / CLOCKS_PER_SEC);
            fflush(stdout);
        }
    }
    double secs = (double)(clock() - t0) / CLOCKS_PER_SEC;
    printf("  packed %u rows in %.2fs (%llu probes), n_cells %zu, "
           "density %.1f%%\n", n_ord, secs, probes, high,
           100.0 * (double)n_pair / (double)(high ? high : 1));

    /* ---- verify every packed pair reads back ---- */
    size_t bad = 0, checked = 0;
    for (uint32_t oi = 0; oi < n_ord; ++oi) {
        uint32_t r = order[oi];
        const pair_t *pr = sorted + start[r];
        for (uint32_t j = 0; j < cnt[r]; ++j) {
            size_t idx = (size_t)rowout[r] + pr[j].l;
            ++checked;
            if (idx >= high || outA[idx] != r || outB[idx] != pr[j].cost) ++bad;
        }
    }
    printf("  verify: %zu pairs checked, %zu wrong -> %s\n",
           checked, bad, bad ? "FAIL" : "OK");
    return bad ? 1 : 0;
}
