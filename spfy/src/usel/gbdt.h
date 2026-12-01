#ifndef SPFY_USEL_GBDT_H
#define SPFY_USEL_GBDT_H

#include <stddef.h>
#include <stdint.h>

/* Boosted decision trees for the learned 2.1.5 selector, read from a packed
 * model file (reveng/s215/gbdt_pack.py writes it from a LightGBM text model).
 * Trees are summed in file order in double precision, which is the order and
 * precision LightGBM itself uses, so the raw score is the same number.
 *
 * Two kinds of split, both with LightGBM's own rules:
 *   numeric   a NaN, or a value within 1e-35 of zero, is taken as 0;
 *             value <= threshold goes left
 *   category  NaN goes right; the value is cut to an integer toward zero;
 *             negative goes right; left if its bit is set in the node's set
 *
 * File, little-endian:
 *   "SGBT"  u32 version(2)  u32 n_trees  u32 n_features  u32 transform
 *   f64 sigmoid  u32 n_nodes  u32 n_leaves  u32 n_set_words
 *   n_trees x { u32 node_start, u32 n_internal, u32 leaf_start }
 *   n_nodes x { u16 feature, i16 left, i16 right, u16 kind,
 *               f64 threshold  |  u32 set_start, u32 set_words }
 *   n_leaves x f64
 *   n_set_words x u32
 * A child >= 0 is a node of the same tree, < 0 is leaf ~child. A tree with
 * n_internal == 0 is its first leaf. */

#define SPFY_GBDT_RAW     0u
#define SPFY_GBDT_SIGMOID 1u

#define SPFY_GBDT_NUMERIC  0u
#define SPFY_GBDT_CATEGORY 1u

typedef struct {
    union {
        double threshold;
        struct { uint32_t start, words; } set;
    } u;
    uint16_t feature;
    int16_t  left;
    int16_t  right;
    uint16_t kind;
} spfy_gbdt_node_t;

typedef struct {
    uint32_t node_start;
    uint32_t n_internal;
    uint32_t leaf_start;
} spfy_gbdt_tree_t;

/* The same trees laid out for spfy_gbdt_raw_cols: a node's children sit side
 * by side (kid = left, kid + 1 = right) and a leaf is a node whose kid is
 * itself. */
typedef struct {
    double   threshold;
    uint16_t feature;
    uint16_t kid;
} spfy_gbdt_fnode_t;

typedef struct {
    uint32_t          n_trees;
    uint32_t          n_features;
    uint32_t          transform;
    double            sigmoid;
    spfy_gbdt_tree_t *trees;
    spfy_gbdt_node_t *nodes;
    double           *leaves;
    uint32_t         *set_words;
    int               has_category;
    /* numeric-only models: tree t is fnodes[fstart[t] ..], 2 * n_internal + 1
     * nodes from the root; fvals holds each leaf node's value; fdeep is the
     * deepest leaf of any tree; froot[t] numbers the tree's first split among
     * the n_froot different ones. NULL otherwise. */
    spfy_gbdt_fnode_t *fnodes;
    double            *fvals;
    uint32_t          *fstart;
    uint32_t          *froot;
    uint32_t           fdeep;
    uint32_t           n_froot;
} spfy_gbdt_t;

int    spfy_gbdt_parse(const uint8_t *buf, size_t n, spfy_gbdt_t *out);
int    spfy_gbdt_load(const char *path, spfy_gbdt_t *out);
void   spfy_gbdt_free(spfy_gbdt_t *m);

/* x holds n_features values. raw = the summed leaves; predict applies the
 * model's transform (sigmoid for the yes/no models, none for the others). */
double spfy_gbdt_raw(const spfy_gbdt_t *m, const double *x);
double spfy_gbdt_predict(const spfy_gbdt_t *m, const double *x);

/* Raw scores of n rows (x: n x n_features), the same numbers as
 * spfy_gbdt_raw row by row: each tree is walked for every row before the
 * next tree, and a row's leaves are still added in tree order.
 * ⚠ x is scratch: for a model with numeric splits only, NaN and
 * within-1e-35-of-zero values are overwritten with 0 first (what the walk
 * reads them as anyway). */
void   spfy_gbdt_raw_rows(const spfy_gbdt_t *m, double *x, size_t n, double *out);

/* The same n raw scores from the rows turned on their side: feature f of row
 * r is cols[f * n + r]. The rows go down a tree as one set, split in two at
 * each node the set meets by reading that node's one column, so a tree costs
 * a pass over the rows per level instead of a walk per row; a row's leaves
 * are still added in tree order, so every score is the same number. This is
 * what makes the learned selector affordable on one thread.
 * A model with a category split is scored a row at a time instead, as is
 * every model under SPFY_GBDT_PLAIN=1 (to compare the two).
 * ⚠ cols is scratch, as x is above. Returns SPFY_E_NOMEM or SPFY_OK. */
int    spfy_gbdt_raw_cols(const spfy_gbdt_t *m, double *cols, size_t n, double *out);

/* The same again for rows that come in groups sharing their first n_same
 * features: group g is rows first[g] .. first[g + 1) (never empty; first has
 * n_groups + 1 entries), same[f * n_groups + g] is its shared feature f and
 * own[f * n + r] is feature n_same + f of row r, n = first[n_groups]. Whole
 * groups go down a tree together and only a group whose rows part ways at a
 * node is followed row by row from there.
 * ⚠ same and own are scratch. */
int    spfy_gbdt_raw_groups(const spfy_gbdt_t *m, double *same, double *own, const uint32_t *first,
                            size_t n_groups, size_t n_same, double *out);

#endif
