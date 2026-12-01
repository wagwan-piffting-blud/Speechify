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

#endif
