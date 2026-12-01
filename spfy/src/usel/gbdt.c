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

static double le_f64(const uint8_t *p)
{
    uint64_t v = (uint64_t)spfy_le_u32(p) | ((uint64_t)spfy_le_u32(p + 4) << 32);
    double d;
    memcpy(&d, &v, sizeof d);
    return d;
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
    return SPFY_OK;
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

double spfy_gbdt_predict(const spfy_gbdt_t *m, const double *x)
{
    double raw = spfy_gbdt_raw(m, x);
    if (m->transform == SPFY_GBDT_SIGMOID) return 1.0 / (1.0 + exp(-m->sigmoid * raw));
    return raw;
}
