#ifndef SPFY_USEL_S215_H
#define SPFY_USEL_S215_H

#include <stddef.h>
#include <stdint.h>

#include "gbdt.h"

/* The learned Speechify 2.1.5 unit selector (reveng/s215/tom_chain.py),
 * loaded from one model file (reveng/s215/s215_pack.py). Nothing here is on
 * the default synthesis path.
 *
 * Model file, little-endian: "S215" u32 version(1) u32 n_entries u32 0,
 * n_entries x { char name[24], u32 type, u32 ndim, u32 dims[4], u64 offset,
 * u64 bytes }, then the data, every entry on a multiple of 8. */

#define SPFY_S215_SP     4u
#define SPFY_S215_LOOK  12u
#define SPFY_S215_NBRK  16u
#define SPFY_S215_NPX   33u

typedef struct {
    /* the file, mapped where the platform can (only the pages a search
     * touches are then read) */
    uint8_t *buf;
    size_t   n_buf;
    int      mapped;

    uint32_t n_units, nl, K, LA, EXT, NF, O_BRK, O_PROP, NPROP, n_ucols, n_ac, n_lists;
    uint32_t v2_flags, K_alt, K_prop, M_unlisted, P_unlisted, has_jnet, j_dim;
    int32_t  pau, curve_off, curve_max;

    const int32_t *cls, *ctx, *f0_start, *f0_mid, *f0_end, *dur_like, *file_idx;
    const int32_t *jt_left, *jt_ptr, *list_keys, *list_ptr, *list_units, *l2f, *short_alt;
    const uint8_t *cont, *sp, *compat, *keep, *carrier;
    const float   *T, *llr, *U, *uprops, *prop_sd, *acz, *phone_dur, *jt_cost, *j_end, *j_start;
    const double  *curve;
    double         j_scale, j_off;
    float          j_sp[4];
    double         w_E, w_bL, w_U, w_jtb, w_jtc, w_cw, w_P, w_J, w_T;
    double         w_Low, w_LowFree, w_LowVoiced, w_F, w_Free, w_f0Gain;

    spfy_gbdt_t  stay, entry, pair, unit;
    spfy_gbdt_t *prop;

    const char *labels;      /* nl names, each ending in 0 */
    size_t      labels_len;

    /* Built at load. Units of each class in rising order; each vendor
     * candidate list sorted by unit, with the unit's place in the list. */
    uint32_t  n_classes;
    uint32_t *class_ptr;
    int32_t  *class_units;
    int32_t  *list_sorted;
    int32_t  *list_place;
} spfy_s215_t;

/* One utterance as the front end describes it, plus the per-slot targets.
 * A slot is a half-phone: slot s is half (s & 1) of sound s / 2. */
typedef struct {
    uint32_t       n_phones;
    const int32_t *label;    /* the voice's label id per sound, -1 unknown */
    const int32_t *cat;      /* 0..959 */
    const int32_t *phrase;
    const int32_t *edge;
    const float   *tg;       /* 2n x 5: stock duration mean/scale, pitch mean/scale, flag; tg[0] NaN = none */
    const float   *brk;      /* n x 16 */
    const float   *props;    /* 2n x NPROP learned targets */
    const float   *propx;    /* 2n x 33 inputs of the learned-target models */
} spfy_s215_text_t;

int  spfy_s215_load(const char *path, spfy_s215_t *out);
void spfy_s215_free(spfy_s215_t *m);

/* The slot's class (label * 2 + half, -1 unknown), its four neighbour
 * labels (two before, two after; the pause label outside the phrase), its
 * category and edge mark. */
void spfy_s215_target(const spfy_s215_t *m, const spfy_s215_text_t *t, uint32_t s,
                      int32_t *c, int32_t tl[4], int32_t *cat, int32_t *edge);

/* Candidate units for a slot, rising: the K cheapest of its class by
 * neighbour-label cost (equal cost: lower unit first), the members of the
 * vendor list for its left-centre-right key, and the continuation of every
 * unit in prev[0..n_prev). Returns the count; *out is malloc'd. */
int  spfy_s215_candidates(const spfy_s215_t *m, int32_t c, const int32_t tl[4],
                          const int32_t *prev, uint32_t n_prev,
                          int32_t **out, uint32_t *out_n);

/* F: n x NF, one row per unit. */
void spfy_s215_feats(const spfy_s215_t *m, const spfy_s215_text_t *t, uint32_t s,
                     int32_t c, const int32_t tl[4], int32_t cat, int32_t edge,
                     const int32_t *units, uint32_t n, float *F);

/* An utterance built from the front end's tagged output ("%% #{. pau(p25)
 * <word (..) pos,0 [.1 hh(p100) iy(p100) ] > ... } %%"). t points into the
 * arrays owned here. brk is NULL when the break parse and the sound parse
 * disagree on the number of sounds. */
typedef struct {
    spfy_s215_text_t t;
    int32_t *label, *cat, *phrase, *edge;
    float   *brk, *tg, *props, *propx;
} spfy_s215_utt_t;

int  spfy_s215_parse_fe(const spfy_s215_t *m, const char *fe, size_t n, spfy_s215_utt_t *u);
/* tg: 2 * n_phones x 5 stock targets (copied), or NULL. Fills the inputs of
 * the learned-target models and their 53 predictions per slot; without tg
 * or brk there are none, as in the Python. */
int  spfy_s215_learned_targets(const spfy_s215_t *m, spfy_s215_utt_t *u, const float *tg);
void spfy_s215_utt_free(spfy_s215_utt_t *u);

/* Everything the search needs for one slot. n == 0: the slot's sound is
 * unknown to the voice and ends a run. */
typedef struct {
    uint32_t n;
    int32_t *cand;
    float   *F;        /* n x NF */
    double  *z;        /* stay/leave raw score: below 0 = stay */
    float   *look;     /* n x 12 */
    float   *e;        /* landing cost: log-sum-exp of the slot's landing scores minus the unit's */
    float   *uc;       /* minus the per-unit score */
    float   *c_stay, *c_leave;
    /* pairs (candidate of the slot before -> candidate here) that the
     * voice's join table lists, in candidate order */
    uint32_t n_pairs;
    int32_t *pair_cand, *pair_prev;   /* indices into this slot's / the previous slot's cand */
    float   *pair_cost, *pair_e;
} spfy_s215_slot_t;

/* slots[0..n_slots) are consecutive half-phones of one stretch of text. */
int  spfy_s215_prepare(const spfy_s215_t *m, const spfy_s215_text_t *t,
                       const int32_t *slots, uint32_t n_slots, spfy_s215_slot_t *out);
/* picks[k] = the unit for slots[k], -1 where the slot has no candidates. */
int  spfy_s215_decode(const spfy_s215_t *m, const spfy_s215_slot_t *sl, uint32_t n_slots, int32_t *picks);

/* What the search did at each slot of its path, for the trace stream
 * (spfy_s215_decode_ex). Recording it changes no pick and no cost.
 * cum = min(stay, jump) + own, or land + own at a start. */
enum {
    SPFY_S215_MV_NONE = 0,  /* no candidates: the slot is left to the stock search */
    SPFY_S215_MV_START,     /* first slot of a run */
    SPFY_S215_MV_STAY,      /* continues the unit before in its recording */
    SPFY_S215_MV_JUMP,      /* arrives from another state (pitch step, join net, unlisted pairs) */
    SPFY_S215_MV_PAIR,      /* as JUMP, priced by a pair the voice's join table lists */
    SPFY_S215_MV_DROP       /* a unit the model does not keep */
};
typedef struct {
    int     move;
    int32_t from;   /* unit of the state before, -1 at a start */
    float   cum;    /* the path's accumulated cost here */
    float   prev;   /* the state before's accumulated cost */
    float   stay;   /* prev of the unit before + its stay cost; inf: cannot stay */
    float   jump;   /* best arrival from another state + land; inf: none */
    float   trans;  /* stay: the stay cost; jump/pair: arrival beyond prev, leave included */
    float   leave;  /* the leave penalty inside trans (jump / pair), else 0 */
    float   land;   /* wE * landing cost (paid on a start or jump) */
    float   own;    /* wU * unit cost + target distance */
} spfy_s215_step_t;
/* steps[k] (n_slots of them) is filled for the decoded path; NULL = as spfy_s215_decode. */
int  spfy_s215_decode_ex(const spfy_s215_t *m, const spfy_s215_slot_t *sl, uint32_t n_slots, int32_t *picks,
                         spfy_s215_step_t *steps);
/* A candidate's cost as the first slot of a run prices it (wE * e + wU * uc + target distance), and that
 * target distance: the order the trace stream ranks candidates in. */
void spfy_s215_cand_cost(const spfy_s215_t *m, const spfy_s215_slot_t *o, uint32_t c, float *local, float *td);
void spfy_s215_slots_free(spfy_s215_slot_t *sl, uint32_t n_slots);

#endif
