#include "gbdt.h"

#include "../../include/spfy/spfy.h"
#include "../common/file_io.h"
#include "../common/le.h"
#include "../common/log.h"

#include <math.h>
#include <stdlib.h>
#include <string.h>

#define GBDT_HEAD 40u
/* LightGBM reads any value this close to zero as zero (its kZeroThreshold,
 * 1e-35f); splits "below zero" / "above zero" sit exactly on it. Written as
 * the float's exact bits: the rest of this build evaluates `1e-35f` in x87
 * extended precision, which is a different number. */
#define GBDT_ZERO 0x1.a95a5cp-117
/* mingw's isnan() spells out its float variant for a double argument, which
 * -Wconversion reports; the builtin is type-generic and gives the same answer. */
#define GBDT_ISNAN(v) __builtin_isnan(v)
#define GBDT_NO_ROOT 0xffffffffu

static double le_f64(const uint8_t *p)
{
    uint64_t v = (uint64_t)spfy_le_u32(p) | ((uint64_t)spfy_le_u32(p + 4) << 32);
    double d;
    memcpy(&d, &v, sizeof d);
    return d;
}

static void fast_free(spfy_gbdt_t *m)
{
    free(m->fnodes);
    free(m->fvals);
    free(m->fstart);
    free(m->froot);
    m->fnodes = NULL;
    m->fvals = NULL;
    m->fstart = NULL;
    m->froot = NULL;
    m->n_froot = 0;
}

/* Lays the trees out for spfy_gbdt_raw_cols, root first, level by level.
 * Left undone -- the model is then walked a row at a time -- for category
 * splits, for a NaN threshold (`v > NaN` is not the opposite of `v <= NaN`)
 * and for a file whose nodes do not form trees (a node with two parents). */
static int fast_build(spfy_gbdt_t *m)
{
    if (m->has_category) return SPFY_OK;
    uint64_t total = 0;
    uint32_t widest = 1;
    for (uint32_t t = 0; t < m->n_trees; ++t) {
        total += 2u * (uint64_t)m->trees[t].n_internal + 1u;
        if (m->trees[t].n_internal > widest) widest = m->trees[t].n_internal;
    }
    if (!total || total > 0x10000000u) return SPFY_OK;
    m->fnodes = (spfy_gbdt_fnode_t *)calloc((size_t)total, sizeof *m->fnodes);
    m->fvals  = (double *)calloc((size_t)total, sizeof *m->fvals);
    m->fstart = (uint32_t *)malloc(m->n_trees * sizeof *m->fstart);
    m->froot  = (uint32_t *)malloc(m->n_trees * sizeof *m->froot);
    uint16_t *queue = (uint16_t *)malloc(widest * sizeof *queue);
    uint16_t *place = (uint16_t *)malloc(widest * sizeof *place);
    uint16_t *depth = (uint16_t *)malloc(widest * sizeof *depth);
    int ok = m->fnodes && m->fvals && m->fstart && m->froot && queue && place && depth;
    int rc = ok ? SPFY_OK : SPFY_E_NOMEM;
    uint32_t off = 0;
    m->fdeep = 0;
    for (uint32_t t = 0; t < m->n_trees && ok; ++t) {
        const spfy_gbdt_tree_t *tr = &m->trees[t];
        spfy_gbdt_fnode_t *fn = m->fnodes + off;
        double *fv = m->fvals + off;
        const uint32_t n_int = tr->n_internal;
        m->fstart[t] = off;
        off += 2u * n_int + 1u;
        if (!n_int) {
            fn[0].threshold = INFINITY;
            fv[0] = m->leaves[tr->leaf_start];
            continue;
        }
        uint32_t head = 0, tail = 1, used = 1;
        queue[0] = 0;
        place[0] = 0;
        depth[0] = 0;
        while (head < tail && ok) {
            uint32_t i = queue[head++], p = place[i];
            const spfy_gbdt_node_t *nd = &m->nodes[tr->node_start + i];
            int32_t c[2] = { nd->left, nd->right };
            if (GBDT_ISNAN(nd->u.threshold)) { ok = 0; break; }
            if ((uint32_t)depth[i] + 1u > m->fdeep) m->fdeep = (uint32_t)depth[i] + 1u;
            fn[p].threshold = nd->u.threshold;
            fn[p].feature = nd->feature;
            fn[p].kid = (uint16_t)used;
            for (int k = 0; k < 2; ++k) {
                uint32_t q = used++;
                if (c[k] < 0) {
                    fn[q].threshold = INFINITY;
                    fn[q].kid = (uint16_t)q;
                    fv[q] = m->leaves[tr->leaf_start + (uint32_t)~c[k]];
                } else if (tail < n_int) {
                    place[c[k]] = (uint16_t)q;
                    depth[c[k]] = (uint16_t)(depth[i] + 1u);
                    queue[tail++] = (uint16_t)c[k];
                } else {
                    ok = 0;
                }
            }
        }
    }
    /* Trees that open with the same split get the same number: a call makes
     * that split of its rows once (spfy_gbdt_raw_cols). */
    for (uint32_t t = 0; t < m->n_trees && ok; ++t) {
        const spfy_gbdt_fnode_t *root = &m->fnodes[m->fstart[t]];
        m->froot[t] = GBDT_NO_ROOT;
        if (!root->kid) continue;
        for (uint32_t u = 0; u < t && m->froot[t] == GBDT_NO_ROOT; ++u) {
            const spfy_gbdt_fnode_t *other = &m->fnodes[m->fstart[u]];
            if (other->kid && other->feature == root->feature && other->threshold == root->threshold)
                m->froot[t] = m->froot[u];
        }
        if (m->froot[t] == GBDT_NO_ROOT) m->froot[t] = m->n_froot++;
    }
    free(queue);
    free(place);
    free(depth);
    if (!ok) fast_free(m);
    return rc;
}

int spfy_gbdt_parse(const uint8_t *buf, size_t n, spfy_gbdt_t *out)
{
    if (!buf || !out) return SPFY_E_INVAL;
    memset(out, 0, sizeof *out);
    if (n < GBDT_HEAD || memcmp(buf, "SGBT", 4) != 0 || spfy_le_u32(buf + 4) != 2u) {
        spfy_log_err("gbdt: not a version 2 SGBT model");
        return SPFY_E_FORMAT;
    }
    uint32_t n_trees  = spfy_le_u32(buf + 8);
    uint32_t n_feat   = spfy_le_u32(buf + 12);
    uint32_t n_nodes  = spfy_le_u32(buf + 28);
    uint32_t n_leaves = spfy_le_u32(buf + 32);
    uint32_t n_words  = spfy_le_u32(buf + 36);
    uint64_t need = (uint64_t)GBDT_HEAD + (uint64_t)n_trees * 12u + (uint64_t)n_nodes * 16u
                  + (uint64_t)n_leaves * 8u + (uint64_t)n_words * 4u;
    if (need != (uint64_t)n || n_feat == 0 || n_feat > 65535u) {
        spfy_log_err("gbdt: size %zu does not match its header", n);
        return SPFY_E_FORMAT;
    }
    out->n_trees    = n_trees;
    out->n_features = n_feat;
    out->transform  = spfy_le_u32(buf + 16);
    out->sigmoid    = le_f64(buf + 20);
    out->trees     = (spfy_gbdt_tree_t *)malloc((n_trees ? n_trees : 1u) * sizeof *out->trees);
    out->nodes     = (spfy_gbdt_node_t *)malloc((n_nodes ? n_nodes : 1u) * sizeof *out->nodes);
    out->leaves    = (double *)malloc((n_leaves ? n_leaves : 1u) * sizeof *out->leaves);
    out->set_words = (uint32_t *)malloc((n_words ? n_words : 1u) * sizeof *out->set_words);
    if (!out->trees || !out->nodes || !out->leaves || !out->set_words) {
        spfy_gbdt_free(out);
        return SPFY_E_NOMEM;
    }
    const uint8_t *p = buf + GBDT_HEAD;
    for (uint32_t t = 0; t < n_trees; ++t, p += 12) {
        out->trees[t].node_start = spfy_le_u32(p);
        out->trees[t].n_internal = spfy_le_u32(p + 4);
        out->trees[t].leaf_start = spfy_le_u32(p + 8);
    }
    for (uint32_t i = 0; i < n_nodes; ++i, p += 16) {
        spfy_gbdt_node_t *nd = &out->nodes[i];
        nd->feature = spfy_le_u16(p);
        nd->left    = (int16_t)spfy_le_u16(p + 2);
        nd->right   = (int16_t)spfy_le_u16(p + 4);
        nd->kind    = spfy_le_u16(p + 6);
        if (nd->kind == SPFY_GBDT_CATEGORY) {
            nd->u.set.start = spfy_le_u32(p + 8);
            nd->u.set.words = spfy_le_u32(p + 12);
        } else {
            nd->u.threshold = le_f64(p + 8);
        }
    }
    for (uint32_t i = 0; i < n_leaves; ++i, p += 8) out->leaves[i] = le_f64(p);
    for (uint32_t i = 0; i < n_words; ++i, p += 4) out->set_words[i] = spfy_le_u32(p);

    /* Every index a walk can reach is checked here, once, so the walk
     * itself needs no bounds tests. */
    for (uint32_t t = 0; t < n_trees; ++t) {
        const spfy_gbdt_tree_t *tr = &out->trees[t];
        uint64_t n_int = tr->n_internal;
        if ((uint64_t)tr->node_start + n_int > n_nodes
            || (uint64_t)tr->leaf_start + n_int + 1u > n_leaves || n_int > 32767u) {
            spfy_log_err("gbdt: tree %u runs past the model", t);
            spfy_gbdt_free(out);
            return SPFY_E_FORMAT;
        }
        for (uint32_t i = 0; i < tr->n_internal; ++i) {
            const spfy_gbdt_node_t *nd = &out->nodes[tr->node_start + i];
            int32_t c[2] = { nd->left, nd->right };
            int bad = nd->feature >= n_feat || nd->kind > SPFY_GBDT_CATEGORY;
            if (nd->kind == SPFY_GBDT_CATEGORY) out->has_category = 1;
            if (nd->kind == SPFY_GBDT_CATEGORY)
                bad = bad || (uint64_t)nd->u.set.start + nd->u.set.words > n_words;
            for (int k = 0; k < 2 && !bad; ++k) {
                /* A child node must come after its parent, so a walk ends. */
                bad = c[k] >= 0 ? (c[k] <= (int32_t)i || (uint32_t)c[k] >= tr->n_internal)
                                : ((uint32_t)~c[k] > tr->n_internal);
            }
            if (bad) {
                spfy_log_err("gbdt: tree %u node %u is malformed", t, i);
                spfy_gbdt_free(out);
                return SPFY_E_FORMAT;
            }
        }
    }
    int rc = fast_build(out);
    if (rc != SPFY_OK) spfy_gbdt_free(out);
    return rc;
}

int spfy_gbdt_load(const char *path, spfy_gbdt_t *out)
{
    uint8_t *buf = NULL;
    size_t n = 0;
    int rc = spfy_slurp_file(path, &buf, &n);
    if (rc != SPFY_OK) return rc;
    rc = spfy_gbdt_parse(buf, n, out);
    free(buf);
    return rc;
}

void spfy_gbdt_free(spfy_gbdt_t *m)
{
    if (!m) return;
    free(m->trees);
    free(m->nodes);
    free(m->leaves);
    free(m->set_words);
    fast_free(m);
    memset(m, 0, sizeof *m);
}

double spfy_gbdt_raw(const spfy_gbdt_t *m, const double *x)
{
    double sum = 0.0;
    for (uint32_t t = 0; t < m->n_trees; ++t) {
        const spfy_gbdt_tree_t *tr = &m->trees[t];
        const spfy_gbdt_node_t *nodes = m->nodes + tr->node_start;
        int32_t i = tr->n_internal ? 0 : -1;
        while (i >= 0) {
            const spfy_gbdt_node_t *nd = &nodes[i];
            double v = x[nd->feature];
            if (nd->kind == SPFY_GBDT_CATEGORY) {
                int left = 0;
                if (!GBDT_ISNAN(v) && v > -1.0 && v < 2147483648.0) {
                    uint32_t c = (uint32_t)(int32_t)v;
                    if ((c >> 5) < nd->u.set.words)
                        left = (int)((m->set_words[nd->u.set.start + (c >> 5)] >> (c & 31u)) & 1u);
                }
                i = left ? nd->left : nd->right;
            } else {
                if (GBDT_ISNAN(v) || fabs(v) <= GBDT_ZERO) v = 0.0;
                i = v <= nd->u.threshold ? nd->left : nd->right;
            }
        }
        sum += m->leaves[tr->leaf_start + (uint32_t)~i];
    }
    return sum;
}

void spfy_gbdt_raw_rows(const spfy_gbdt_t *m, double *x, size_t n, double *out)
{
    const size_t nf = m->n_features;
    for (size_t r = 0; r < n; ++r) out[r] = 0.0;
    if (!m->has_category) {
        for (size_t i = 0; i < n * nf; ++i)
            if (GBDT_ISNAN(x[i]) || fabs(x[i]) <= GBDT_ZERO) x[i] = 0.0;
    }
    for (uint32_t t = 0; t < m->n_trees; ++t) {
        const spfy_gbdt_tree_t *tr = &m->trees[t];
        const spfy_gbdt_node_t *nodes = m->nodes + tr->node_start;
        const double *leaves = m->leaves + tr->leaf_start;
        if (!tr->n_internal) {
            for (size_t r = 0; r < n; ++r) out[r] += leaves[0];
        } else if (!m->has_category) {
            const double *row = x;
            for (size_t r = 0; r < n; ++r, row += nf) {
                int32_t i = 0;
                do {
                    const spfy_gbdt_node_t *nd = &nodes[i];
                    i = row[nd->feature] <= nd->u.threshold ? nd->left : nd->right;
                } while (i >= 0);
                out[r] += leaves[(uint32_t)~i];
            }
        } else {
            const double *row = x;
            for (size_t r = 0; r < n; ++r, row += nf) {
                int32_t i = 0;
                do {
                    const spfy_gbdt_node_t *nd = &nodes[i];
                    double v = row[nd->feature];
                    if (nd->kind == SPFY_GBDT_CATEGORY) {
                        int left = 0;
                        if (!GBDT_ISNAN(v) && v > -1.0 && v < 2147483648.0) {
                            uint32_t c = (uint32_t)(int32_t)v;
                            if ((c >> 5) < nd->u.set.words)
                                left = (int)((m->set_words[nd->u.set.start + (c >> 5)] >> (c & 31u)) & 1u);
                        }
                        i = left ? nd->left : nd->right;
                    } else {
                        if (GBDT_ISNAN(v) || fabs(v) <= GBDT_ZERO) v = 0.0;
                        i = v <= nd->u.threshold ? nd->left : nd->right;
                    }
                } while (i >= 0);
                out[r] += leaves[(uint32_t)~i];
            }
        }
    }
}

static int plain_walk(void)
{
    static int plain = -1;
    if (plain < 0) {
        const char *e = getenv("SPFY_GBDT_PLAIN");
        plain = e && *e && *e != '0';
    }
    return plain;
}

typedef struct {
    uint32_t        at, lo, hi;
    const uint32_t *src;
} pending_t;

/* Splits the set src[lo .. hi) by one column into dst[lo .. hi): the
 * entries whose value is at or under thr packed from lo up, the others from
 * hi down. Returns where the others start. Each entry is written to both
 * ends, so nothing in the loop branches on the data. */
static inline uint32_t split_set(const uint32_t *src, uint32_t *dst, uint32_t lo, uint32_t hi,
                                 const double *col, double thr)
{
    uint32_t l = lo;
    for (uint32_t i = lo; i < hi; ++i) {
        uint32_t e = src[i];
        dst[l] = e;
        dst[hi - 1u - i + l] = e;
        l += (uint32_t)!(col[e] > thr);
    }
    return l;
}

/* The rows src[lo .. hi) from node `at` of one tree down to their leaves,
 * whose values go onto out. A split writes its two parts into whichever of
 * bufs src is not, and the second part waits on `wait` while the first is
 * followed down, where nothing writes over it. */
static void rows_down(const spfy_gbdt_fnode_t *nodes, const double *vals, const double *cols, size_t n,
                      uint32_t *bufs[2], pending_t *wait, uint32_t at, uint32_t lo, uint32_t hi,
                      const uint32_t *src, double *out)
{
    uint32_t n_wait = 0;
    for (;;) {
        const spfy_gbdt_fnode_t *nd = &nodes[at];
        if (nd->kid != at) {
            uint32_t *dst = src == bufs[0] ? bufs[1] : bufs[0];
            uint32_t l = split_set(src, dst, lo, hi, cols + (size_t)nd->feature * n, nd->threshold);
            src = dst;
            if (l == lo) {
                at = (uint32_t)nd->kid + 1u;
            } else {
                if (l < hi) {
                    wait[n_wait].at = (uint32_t)nd->kid + 1u;
                    wait[n_wait].lo = l;
                    wait[n_wait].hi = hi;
                    wait[n_wait].src = src;
                    ++n_wait;
                    hi = l;
                }
                at = nd->kid;
            }
            continue;
        }
        const double v = vals[at];
        for (uint32_t i = lo; i < hi; ++i) out[src[i]] += v;
        if (!n_wait) break;
        --n_wait;
        at = wait[n_wait].at;
        lo = wait[n_wait].lo;
        hi = wait[n_wait].hi;
        src = wait[n_wait].src;
    }
}

int spfy_gbdt_raw_cols(const spfy_gbdt_t *m, double *cols, size_t n, double *out)
{
    const size_t nf = m->n_features;
    if (!n) return SPFY_OK;
    if (!m->fnodes || plain_walk() || n > 0x7fffffffu) {
        double *row = (double *)malloc(nf * sizeof *row);
        if (!row) return SPFY_E_NOMEM;
        for (size_t r = 0; r < n; ++r) {
            for (size_t f = 0; f < nf; ++f) row[f] = cols[f * n + r];
            out[r] = spfy_gbdt_raw(m, row);
        }
        free(row);
        return SPFY_OK;
    }
    /* held: the rows as each distinct first split parts them, made when the
     * first tree that opens with it comes up; cut: where its second part
     * starts, plus one (0 = not made yet). */
    uint32_t *bufs[2];
    bufs[0] = (uint32_t *)malloc(n * 2u * sizeof **bufs);
    uint32_t *held = (uint32_t *)malloc((m->n_froot ? m->n_froot : 1u) * n * sizeof *held);
    uint32_t *cut = (uint32_t *)calloc(m->n_froot ? m->n_froot : 1u, sizeof *cut);
    pending_t *wait = (pending_t *)malloc(((size_t)m->fdeep + 1u) * sizeof *wait);
    if (!bufs[0] || !held || !cut || !wait) {
        free(bufs[0]);
        free(held);
        free(cut);
        free(wait);
        return SPFY_E_NOMEM;
    }
    bufs[1] = bufs[0] + n;
    for (size_t i = 0; i < n * nf; ++i)
        if (GBDT_ISNAN(cols[i]) || fabs(cols[i]) <= GBDT_ZERO) cols[i] = 0.0;
    for (size_t r = 0; r < n; ++r) out[r] = 0.0;
    for (uint32_t t = 0; t < m->n_trees; ++t) {
        const spfy_gbdt_fnode_t *nodes = m->fnodes + m->fstart[t];
        const double *vals = m->fvals + m->fstart[t];
        const uint32_t kid = nodes[0].kid, id = m->froot[t];
        if (!kid) {
            for (size_t r = 0; r < n; ++r) out[r] += vals[0];
            continue;
        }
        uint32_t *part = held + (size_t)id * n;
        if (!cut[id]) {
            const double *col = cols + (size_t)nodes[0].feature * n;
            const double thr = nodes[0].threshold;
            uint32_t l = 0;
            for (uint32_t r = 0; r < (uint32_t)n; ++r) {
                part[l] = r;
                part[(uint32_t)n - 1u - r + l] = r;
                l += (uint32_t)!(col[r] > thr);
            }
            cut[id] = l + 1u;
        }
        const uint32_t l = cut[id] - 1u;
        if (l) rows_down(nodes, vals, cols, n, bufs, wait, kid, 0, l, part, out);
        if (l < (uint32_t)n) rows_down(nodes, vals, cols, n, bufs, wait, kid + 1u, l, (uint32_t)n, part, out);
    }
    free(bufs[0]);
    free(held);
    free(cut);
    free(wait);
    return SPFY_OK;
}

/* The rows of one group from node `at` of a tree down, as rows_down takes a
 * row set: for the rare group whose rows part ways. A shared column sends
 * them all the same way. */
static void group_apart(const spfy_gbdt_fnode_t *nodes, const double *vals, const double *same, size_t n_groups,
                        size_t g, const double *own, size_t n, size_t n_same, uint32_t *bufs[2], pending_t *wait,
                        uint32_t at, uint32_t row0, uint32_t count, double *out)
{
    uint32_t n_wait = 0, lo = 0, hi = count;
    const uint32_t *src = bufs[0];
    for (uint32_t i = 0; i < count; ++i) bufs[0][i] = row0 + i;
    for (;;) {
        const spfy_gbdt_fnode_t *nd = &nodes[at];
        if (nd->kid != at) {
            if (nd->feature < n_same) {
                at = (uint32_t)nd->kid + (uint32_t)(same[(size_t)nd->feature * n_groups + g] > nd->threshold);
                continue;
            }
            uint32_t *dst = src == bufs[0] ? bufs[1] : bufs[0];
            uint32_t l = split_set(src, dst, lo, hi, own + ((size_t)nd->feature - n_same) * n, nd->threshold);
            src = dst;
            if (l == lo) {
                at = (uint32_t)nd->kid + 1u;
            } else {
                if (l < hi) {
                    wait[n_wait].at = (uint32_t)nd->kid + 1u;
                    wait[n_wait].lo = l;
                    wait[n_wait].hi = hi;
                    wait[n_wait].src = src;
                    ++n_wait;
                    hi = l;
                }
                at = nd->kid;
            }
            continue;
        }
        const double v = vals[at];
        for (uint32_t i = lo; i < hi; ++i) out[src[i]] += v;
        if (!n_wait) break;
        --n_wait;
        at = wait[n_wait].at;
        lo = wait[n_wait].lo;
        hi = wait[n_wait].hi;
        src = wait[n_wait].src;
    }
}

int spfy_gbdt_raw_groups(const spfy_gbdt_t *m, double *same, double *own, const uint32_t *first,
                         size_t n_groups, size_t n_same, double *out)
{
    const size_t nf = m->n_features;
    if (!n_groups) return SPFY_OK;
    if (n_same > nf) return SPFY_E_INVAL;
    const size_t n = first[n_groups], n_own = nf - n_same;
    if (!m->fnodes || plain_walk()) {
        double *row = (double *)malloc(nf * sizeof *row);
        if (!row) return SPFY_E_NOMEM;
        for (size_t g = 0; g < n_groups; ++g) {
            for (size_t f = 0; f < n_same; ++f) row[f] = same[f * n_groups + g];
            for (size_t r = first[g]; r < first[g + 1u]; ++r) {
                for (size_t f = 0; f < n_own; ++f) row[n_same + f] = own[f * n + r];
                out[r] = spfy_gbdt_raw(m, row);
            }
        }
        free(row);
        return SPFY_OK;
    }
    /* Groups go down a tree as rows do in rows_down, a set of them split at
     * each node. A shared column sends a whole group one way. So does a
     * column of the rows' own when the group's least and greatest value in
     * it fall on the same side; a group where they do not leaves the set and
     * its rows are followed from that node by themselves (group_apart). */
    uint32_t *sets[2], *bufs[2];
    sets[0] = (uint32_t *)malloc(n_groups * 3u * sizeof **sets);
    bufs[0] = (uint32_t *)malloc(n * 3u * sizeof **bufs);
    pending_t *wait = (pending_t *)malloc(((size_t)m->fdeep + 1u) * 2u * sizeof *wait);
    double *span = (double *)malloc((n_own * 2u + 1u) * n_groups * sizeof *span);
    if (!sets[0] || !bufs[0] || !wait || !span) {
        free(sets[0]);
        free(bufs[0]);
        free(wait);
        free(span);
        return SPFY_E_NOMEM;
    }
    sets[1] = sets[0] + n_groups;
    bufs[1] = bufs[0] + n;
    uint32_t *apart = sets[1] + n_groups, *group_of = bufs[1] + n;
    pending_t *row_wait = wait + m->fdeep + 1u;
    double *least = span, *most = span + n_own * n_groups, *leaf = most + n_own * n_groups;
    for (size_t i = 0; i < n_same * n_groups; ++i)
        if (GBDT_ISNAN(same[i]) || fabs(same[i]) <= GBDT_ZERO) same[i] = 0.0;
    for (size_t i = 0; i < n_own * n; ++i)
        if (GBDT_ISNAN(own[i]) || fabs(own[i]) <= GBDT_ZERO) own[i] = 0.0;
    for (size_t g = 0; g < n_groups; ++g) {
        for (size_t r = first[g]; r < first[g + 1u]; ++r) group_of[r] = (uint32_t)g;
        for (size_t f = 0; f < n_own; ++f) {
            const double *col = own + f * n;
            double a = col[first[g]], z = a;
            for (size_t r = (size_t)first[g] + 1u; r < first[g + 1u]; ++r) {
                if (col[r] < a) a = col[r];
                if (col[r] > z) z = col[r];
            }
            least[f * n_groups + g] = a;
            most[f * n_groups + g] = z;
        }
    }
    for (size_t r = 0; r < n; ++r) out[r] = 0.0;
    for (uint32_t t = 0; t < m->n_trees; ++t) {
        const spfy_gbdt_fnode_t *nodes = m->fnodes + m->fstart[t];
        const double *vals = m->fvals + m->fstart[t];
        uint32_t n_wait = 0, at = 0, lo = 0, hi = (uint32_t)n_groups;
        const uint32_t *src = sets[0];
        for (uint32_t g = 0; g < hi; ++g) sets[0][g] = g;
        for (;;) {
            const spfy_gbdt_fnode_t *nd = &nodes[at];
            if (nd->kid != at) {
                uint32_t *dst = src == sets[0] ? sets[1] : sets[0];
                const double thr = nd->threshold;
                uint32_t l, r;
                if (nd->feature < n_same) {
                    l = r = split_set(src, dst, lo, hi, same + (size_t)nd->feature * n_groups, thr);
                } else {
                    const double *a = least + ((size_t)nd->feature - n_same) * n_groups;
                    const double *z = most + ((size_t)nd->feature - n_same) * n_groups;
                    uint32_t n_apart = 0;
                    l = lo;
                    r = hi;
                    for (uint32_t i = lo; i < hi; ++i) {
                        uint32_t g = src[i];
                        uint32_t right = (uint32_t)(a[g] > thr), left = (uint32_t)!(z[g] > thr);
                        dst[l] = g;
                        dst[r - 1u] = g;
                        apart[n_apart] = g;
                        l += left;
                        r -= right;
                        n_apart += 1u - left - right;
                    }
                    for (uint32_t i = 0; i < n_apart; ++i) {
                        uint32_t g = apart[i];
                        /* its rows get this tree's leaves here; the + 0.0 below changes nothing */
                        leaf[g] = 0.0;
                        group_apart(nodes, vals, same, n_groups, g, own, n, n_same, bufs, row_wait, at,
                                    first[g], first[g + 1u] - first[g], out);
                    }
                }
                src = dst;
                if (l > lo) {
                    if (r < hi) {
                        wait[n_wait].at = (uint32_t)nd->kid + 1u;
                        wait[n_wait].lo = r;
                        wait[n_wait].hi = hi;
                        wait[n_wait].src = src;
                        ++n_wait;
                    }
                    hi = l;
                    at = nd->kid;
                    continue;
                }
                if (r < hi) {
                    lo = r;
                    at = (uint32_t)nd->kid + 1u;
                    continue;
                }
            } else {
                const double v = vals[at];
                for (uint32_t i = lo; i < hi; ++i) leaf[src[i]] = v;
            }
            if (!n_wait) break;
            --n_wait;
            at = wait[n_wait].at;
            lo = wait[n_wait].lo;
            hi = wait[n_wait].hi;
            src = wait[n_wait].src;
        }
        for (size_t r = 0; r < n; ++r) out[r] += leaf[group_of[r]];
    }
    free(sets[0]);
    free(bufs[0]);
    free(wait);
    free(span);
    return SPFY_OK;
}

double spfy_gbdt_predict(const spfy_gbdt_t *m, const double *x)
{
    double raw = spfy_gbdt_raw(m, x);
    if (m->transform == SPFY_GBDT_SIGMOID) return 1.0 / (1.0 + exp(-m->sigmoid * raw));
    return raw;
}
