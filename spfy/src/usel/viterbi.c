/* Viterbi DP for unit selection. */

#include "viterbi.h"
#include "env.h"

#include "../../include/spfy/spfy.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define FORBIDDEN_THRESH 0.0f

int spfy_viterbi_run(const spfy_viterbi_slot_t *slots,
                     uint32_t                   n_slots,
                     spfy_viterbi_join_fn       join,
                     void                      *join_user,
                     uint32_t                  *out_path,
                     float                     *out_total_cost)
{
    if (!slots || n_slots == 0)            return SPFY_E_INVAL;
    if (!out_total_cost && !out_path)      return SPFY_E_INVAL;

    size_t total_cands = 0;
    for (uint32_t s = 0; s < n_slots; ++s) {
        if (slots[s].n_cands == 0)         return SPFY_E_INVAL;
        if (!slots[s].cands)               return SPFY_E_INVAL;
        if (!slots[s].target_cost)         return SPFY_E_INVAL;
        total_cands += slots[s].n_cands;
    }

    size_t       *offsets = calloc(n_slots, sizeof *offsets);
    long double  *fwd     = calloc(total_cands, sizeof *fwd);
    uint32_t     *pred    = calloc(total_cands, sizeof *pred);
    uint8_t      *valid   = calloc(total_cands, sizeof *valid);
    if (!offsets || !fwd || !pred || !valid) {
        free(offsets); free(fwd); free(pred); free(valid);
        return SPFY_E_NOMEM;
    }
    {
        size_t off = 0;
        for (uint32_t s = 0; s < n_slots; ++s) {
            offsets[s] = off;
            off       += slots[s].n_cands;
        }
    }

    {
        const spfy_viterbi_slot_t *s0 = &slots[0];
        for (uint32_t c = 0; c < s0->n_cands; ++c) {
            float t = s0->target_cost[c];
            if (t < FORBIDDEN_THRESH) continue;
            fwd[offsets[0] + c]   = (long double)t;
            pred[offsets[0] + c]  = 0;
            valid[offsets[0] + c] = 1;
        }
    }

    /* Slots 1..N-1: forward[s][c] = T[s][c] + min over p of
     * (forward[s-1][p] + join(p,c)) */
    for (uint32_t s = 1; s < n_slots; ++s) {
        const spfy_viterbi_slot_t *sp = &slots[s - 1];
        const spfy_viterbi_slot_t *sc = &slots[s];
        size_t off_p = offsets[s - 1];
        size_t off_c = offsets[s];

        for (uint32_t c = 0; c < sc->n_cands; ++c) {
            float t = sc->target_cost[c];
            if (t < FORBIDDEN_THRESH) {
                valid[off_c + c] = 0;
                continue;
            }
            long double best  = 0.0L;
            uint32_t    bestp = 0;
            int         have  = 0;
            uint32_t    cuid  = sc->cands[c];

            for (uint32_t p = 0; p < sp->n_cands; ++p) {
                if (!valid[off_p + p]) continue;
                uint32_t puid = sp->cands[p];
                float    j    = join ? join(puid, cuid, join_user) : 0.0f;
                if (j < FORBIDDEN_THRESH) continue;
                long double cand = fwd[off_p + p]
                                 + (long double)j;
                if (!have || cand < best) {
                    best  = cand;
                    bestp = p;
                    have  = 1;
                }
            }
            if (!have) {
                valid[off_c + c] = 0;
                continue;
            }
            fwd[off_c + c]   = best + (long double)t;
            pred[off_c + c]  = bestp;
            valid[off_c + c] = 1;
        }
    }

    uint32_t    last      = n_slots - 1;
    size_t      off_last  = offsets[last];
    long double end_best  = 0.0L;
    uint32_t    end_idx   = 0;
    int         end_have  = 0;
    for (uint32_t c = 0; c < slots[last].n_cands; ++c) {
        if (!valid[off_last + c]) continue;
        long double v = fwd[off_last + c];
        if (!end_have || v < end_best) {
            end_best = v;
            end_idx  = c;
            end_have = 1;
        }
    }
    if (!end_have) {
        free(offsets); free(fwd); free(pred); free(valid);
        return SPFY_E_OOB;
    }

    if (out_path) {
        uint32_t cur = end_idx;
        for (int32_t s = (int32_t)last; s >= 0; --s) {
            out_path[s] = slots[s].cands[cur];
            if (s > 0) cur = pred[offsets[s] + cur];
        }
    }
    if (out_total_cost) *out_total_cost = (float)end_best;

    free(offsets); free(fwd); free(pred); free(valid);
    return SPFY_OK;
}


/* FUN_08e8b620's "no path yet" cost: local_34 = 0x7db48e52 (3e37f). */
static float engine_big_cost(void)
{
    uint32_t bits = 0x7db48e52u;
    float    f;
    memcpy(&f, &bits, sizeof f);
    return f;
}

/* FUN_08e8b580: the shell sort the DP runs over a slot's node array, keyed
 * on the float forward cost (+0x20), right after the slot is filled (slot 0:
 * before the DP, keyed on its target cost). Gaps n/2, n/4, ..., 1. It swaps
 * when a[j] >= a[j+gap] -- EQUAL keys swap too, with no tie-break -- so the
 * order among tied costs is this algorithm's, not the half-phone sort's (a
 * two-way tie comes out reversed). The predecessor scan, its early exit and
 * the final pick all walk this order. */
static void engine_fwd_sort(uint32_t *ord, uint32_t n, const float *key)
{
    for (int32_t gap = (int32_t)n / 2; gap > 0; gap /= 2) {
        for (int32_t i = 0; i + gap < (int32_t)n; ++i) {
            for (int32_t j = i; j >= 0; j -= gap) {
                uint32_t a = ord[j], b = ord[j + gap];
                if (key[a] < key[b]) break;
                ord[j]       = b;
                ord[j + gap] = a;
            }
        }
    }
}

int spfy_viterbi_run_dag(const spfy_viterbi_dag_slot_t *slots,
                         uint32_t                       n_slots,
                         spfy_viterbi_dag_join_fn       join,
                         void                          *join_user,
                         uint32_t                      *out_path_slot,
                         uint32_t                      *out_path_uid,
                         uint32_t                      *out_path_len,
                         float                         *out_total_cost,
                         int                            path_f0_flag)
{
    /* SPFY_DP_ARRAY_ORDER=1: walk cands in slot-array order, no per-slot
     * sort (pre-2026-11-21). SPFY_DP_LONG_FWD=1: long-double forward costs
     * instead of the engine's float +0x20 / float best. A/B only. */
    const int eng_order = (spfy_env("SPFY_DP_ARRAY_ORDER") == NULL);
    const int eng_float = (spfy_env("SPFY_DP_LONG_FWD") == NULL);
    const float big = engine_big_cost();
    if (!slots || n_slots == 0) return SPFY_E_INVAL;
    if (!out_total_cost && !(out_path_slot && out_path_uid && out_path_len))
        return SPFY_E_INVAL;

    /* Compute total candidate count and per-slot offsets. */
    size_t total_cands = 0;
    for (uint32_t s = 0; s < n_slots; ++s) {
        if (slots[s].n_cands > 0 && !slots[s].cands)        return SPFY_E_INVAL;
        if (slots[s].n_cands > 0 && !slots[s].target_cost)  return SPFY_E_INVAL;
        if (slots[s].n_preds  > 0 && !slots[s].preds)       return SPFY_E_INVAL;
        total_cands += slots[s].n_cands;
    }

    size_t      *offsets   = calloc(n_slots,    sizeof *offsets);
    long double *fwd       = calloc(total_cands ? total_cands : 1, sizeof *fwd);
    uint32_t    *predslot  = calloc(total_cands ? total_cands : 1, sizeof *predslot);
    uint32_t    *predcidx  = calloc(total_cands ? total_cands : 1, sizeof *predcidx);
    uint8_t     *valid     = calloc(total_cands ? total_cands : 1, sizeof *valid);
    /* Engine-faithful run-length state propagated through the DP. */
    int32_t     *fwd_c7c   = calloc(total_cands ? total_cands : 1, sizeof *fwd_c7c);
    int32_t     *fwd_c80   = calloc(total_cands ? total_cands : 1, sizeof *fwd_c80);
    /* Engine +0x20 (float forward cost) and the per-slot walk order share
     * one block (free(fwdf) releases both). */
    float       *fwdf      = calloc(2 * (total_cands ? total_cands : 1), sizeof *fwdf);
    uint32_t    *ord       = fwdf ? (uint32_t *)(fwdf + (total_cands ? total_cands : 1)) : NULL;
    if (!offsets || !fwd || !predslot || !predcidx || !valid
        || !fwd_c7c || !fwd_c80 || !fwdf) {
        free(offsets); free(fwd); free(predslot); free(predcidx); free(valid);
        free(fwd_c7c); free(fwd_c80); free(fwdf);
        return SPFY_E_NOMEM;
    }
    {
        size_t off = 0;
        for (uint32_t s = 0; s < n_slots; ++s) {
            offsets[s] = off;
            for (uint32_t c = 0; c < slots[s].n_cands; ++c) ord[off + c] = c;
            off       += slots[s].n_cands;
        }
    }

    for (uint32_t s = 0; s < n_slots; ++s) {
        const spfy_viterbi_dag_slot_t *sc = &slots[s];
        uint32_t nc = sc->n_cands;
        if (nc == 0) continue;
        for (uint32_t c = 0; c < nc; ++c) fwdf[offsets[s] + c] = big;

        /* Determine if this slot is a "source": no valid (non-empty)
         * predecessor. */
        int has_live_pred = 0;
        for (uint32_t pi = 0; pi < sc->n_preds; ++pi) {
            uint32_t p = sc->preds[pi];
            if (p >= s)                continue;
            if (slots[p].n_cands == 0) continue;
            has_live_pred = 1;
            break;
        }

        if (!has_live_pred) {
            for (uint32_t c = 0; c < nc; ++c) {
                float t = sc->target_cost[c];
                fwdf[offsets[s] + c] = t;
                if (t < FORBIDDEN_THRESH) continue;
                fwd[offsets[s] + c]      = (long double)t;
                predslot[offsets[s] + c] = s;
                predcidx[offsets[s] + c] = 0;
                valid[offsets[s] + c]    = 1;
                /* Engine pre-DP init in FUN_08e8b620 (lines 0x8e8b67e/681):
                 *   cand+0x7c = 0; cand+0x80 = 0;
                 * which is exactly the calloc default. The c68>=21 update
                 * branch fires only DURING DP transitions, not at source
                 * slot init. */
            }
            if (eng_order) engine_fwd_sort(ord + offsets[s], nc, fwdf + offsets[s]);
            continue;
        }

        for (uint32_t c = 0; c < nc; ++c) {
            float t = sc->target_cost[c];
            if (t < FORBIDDEN_THRESH) {
                valid[offsets[s] + c] = 0;
                continue;
            }
            uint32_t    cuid    = sc->cands[c];
            long double best    = 0.0L;
            float       best_f  = big;
            uint32_t    bestp_s = 0;
            uint32_t    bestp_c = 0;
            int         have    = 0;

            for (uint32_t pi = 0; pi < sc->n_preds; ++pi) {
                uint32_t p = sc->preds[pi];
                if (p >= s) continue;
                const spfy_viterbi_dag_slot_t *sp = &slots[p];
                if (sp->n_cands == 0) continue;
                size_t off_p = offsets[p];
                for (uint32_t k = 0; k < sp->n_cands; ++k) {
                    uint32_t cp = eng_order ? ord[off_p + k] : k;
                    if (!valid[off_p + cp]) continue;
                    /* Engine early exit: `if (best < pred.fwd) break;`, on
                     * the fwd-sorted order. Result-neutral for joins >= 0. */
                    if (eng_order && eng_float && fwdf[off_p + cp] > best_f) break;
                    /* prev side passes join_key (cand+0x10 in engine) if
                     * available, else uid as a halfphone-leaf fallback. */
                    uint32_t pkey = sp->join_keys ? sp->join_keys[cp]
                                                  : sp->cands[cp];
                    int32_t  pc7c = fwd_c7c[off_p + cp];
                    int32_t  pc80 = fwd_c80[off_p + cp];
                    uint32_t cc6c = sc->c6c ? (uint32_t)sc->c6c[c] : 0u;
                    float    j    = join
                        ? join(pkey, cuid, p, cp, s, c,
                               pc7c, pc80, cc6c, join_user)
                        : 0.0f;
                    if (j < FORBIDDEN_THRESH) continue;
                    if (eng_float) {
                        /* x87: float pred.fwd + float join summed in 80-bit,
                         * FCOM'd against the float best; FST rounds the
                         * winner back to float. */
                        long double cand = (long double)fwdf[off_p + cp]
                                         + (long double)j;
                        if (cand < (long double)best_f) {
                            best_f  = (float)cand;
                            bestp_s = p;
                            bestp_c = cp;
                            have    = 1;
                        }
                        continue;
                    }
                    long double cand = fwd[off_p + cp] + (long double)j;
                    if (!have || cand < best) {
                        best    = cand;
                        bestp_s = p;
                        bestp_c = cp;
                        have    = 1;
                    }
                }
            }
            if (!have) {
                valid[offsets[s] + c] = 0;
                continue;
            }
            if (eng_float) {
                /* FLD +0x2c; FADD +0x20; FSTP +0x20. */
                fwdf[offsets[s] + c] = (float)((long double)t + (long double)best_f);
            } else {
                fwdf[offsets[s] + c] = (float)(best + (long double)t);
            }
            fwd[offsets[s] + c]      = eng_float ? (long double)fwdf[offsets[s] + c]
                                                 : best + (long double)t;
            predslot[offsets[s] + c] = bestp_s;
            predcidx[offsets[s] + c] = bestp_c;
            valid[offsets[s] + c]    = 1;
            /* Engine-faithful run-length update from FUN_08e8b620.
             *   if (cand.c68 >= 21):
             *       cand.c7c = cand.c68
             *       if (weight+0x94 == 0): cand.c80 = cand.c78
             *       else:                  cand.c7c = c68; cand.c80 = 0
             *   else:
             *       cand.c7c = prev.c7c
             *       if (weight+0x94 == 0): cand.c80 = prev.c80 + 1
             *       else:                  cand.c80 = 100  (RESET sentinel)
             *
             * For Tom voice, weight+0x94 != 0 (verified 2026-05-14 via
             * Frida viterbi_c7c hook on mp_009 utt 1: engine has
             * uid=147839 with c68=0 -> c80=100, NOT c80=1). The c80=100
             * makes the next-slot join gate (`prev.c80 < 15`) FAIL,
             * suppressing the F0 curve cost - engine reports miss
             * cost = MISSING_JOIN (1000) exactly, no curve. We had
             * been running the +0x94==0 branch which propagates
             * c80=1 -> gate passes -> curve adds spurious 0.13.
             *
             * SPFY_C7C_LEGACY=1 reverts to the +0x94==0 branch (running
             * counter; matches our old behavior pre-2026-05-14-evening).
             */
            if (sc->c68 && sc->c78) {
                /* 2026-08-10: cfg+0x94 is `tts.voiceCfg.GET_RID_OF_PATH_F0`,
                 * and it is PER-VOICE -- not the constant this used to be.
                 *
                 * Recovered from the config loader at 0x08e913e0..0x08e91470,
                 * a strict `push <key>; call lookup; store` chain:
                 *     ACCENT_PHRASE_SINGLE -> [esi+0x88]
                 *     (unnamed)            -> [esi+0x8c]
                 *     APPLY_ALL_F0_EDGE    -> [esi+0x90]
                 *     GET_RID_OF_PATH_F0   -> [esi+0x94]   <-- this
                 * Controls in the same chain land where the DP decompile says
                 * they should (MISSING_JOIN_COST -> +0x84, F0_EDGE_CHANGE_
                 * WEIGHT -> +0x28), so the mapping is not a coincidence.
                 *
                 * The VCFs agree: tom and felix set it to 1, paulina and
                 * javier OMIT it (so 0). Hard-coding the != 0 branch (right
                 * for tom, verified 2026-05-14) pinned c80 to 100 for the
                 * es-MX voices, which made the join-miss gate
                 * (`prev.c80 < 15`) unable to fire and cost them the F0-edge
                 * penalty entirely -- our missing-join price was a flat
                 * 1000.0 where the engine charged 1000.18.
                 *
                 * Measured: selecting the counter branch gains paulina +7 and
                 * javier +2 and costs tom -5 / felix -1, so it MUST be read
                 * per voice, never fixed.
                 *
                 * SPFY_C7C_LEGACY=1 still forces the counter branch. */
                int c7c_legacy = (spfy_env("SPFY_C7C_LEGACY") != NULL)
                                 || !path_f0_flag;
                uint32_t my68 = sc->c68[c];
                if ((int32_t)my68 >= 21) {
                    fwd_c7c[offsets[s] + c] = (int32_t)my68;
                    fwd_c80[offsets[s] + c] = c7c_legacy
                                              ? (int32_t)sc->c78[c]
                                              : 0;
                } else {
                    fwd_c7c[offsets[s] + c] = fwd_c7c[offsets[bestp_s] + bestp_c];
                    fwd_c80[offsets[s] + c] = c7c_legacy
                        ? (fwd_c80[offsets[bestp_s] + bestp_c] + 1)
                        : 100;
                }
            }
            /* Per DP CELL. Resolve once; pass a path, not "1". */
            static FILE *fd = NULL;
            static int   fd_init = 0;
            if (!fd_init) {
                fd = spfy_dump_stream("SPFY_DAG_FWD_DUMP");
                fd_init = 1;
            }
            if (fd) {
                fprintf(fd, "{\"fwd\":1,\"slot\":%u,\"c\":%u,"
                                "\"uid\":%u,\"pre_dp\":%.6f,"
                                "\"bestp_s\":%u,\"bestp_c\":%u,"
                                "\"fwd\":%.6f}\n",
                        s, c, cuid, (double)t,
                        bestp_s, bestp_c, (double)fwd[offsets[s] + c]);
            }
        }
        if (eng_order) engine_fwd_sort(ord + offsets[s], nc, fwdf + offsets[s]);
    }

    /* Engine's DP picks argmin at the LAST non-empty slot reached. The
     * inner loop in FUN_08e8b620 only enters when n_cands > 0 and
     * updates this+0x10 = local_2c each iteration -- so the "last
     * processed slot" is the highest-index non-empty slot. */
    int32_t last = -1;
    for (int32_t s = (int32_t)n_slots - 1; s >= 0; --s) {
        if (slots[s].n_cands == 0) continue;
        size_t off_s = offsets[s];
        int    any   = 0;
        for (uint32_t c = 0; c < slots[s].n_cands; ++c) {
            if (valid[off_s + c]) { any = 1; break; }
        }
        if (any) { last = s; break; }
    }
    if (last < 0) {
        free(offsets); free(fwd); free(predslot); free(predcidx); free(valid);
        free(fwd_c7c); free(fwd_c80); free(fwdf);
        return SPFY_E_OOB;
    }

    long double end_best = 0.0L;
    uint32_t    end_idx  = 0;
    int         end_have = 0;
    {
        /* Engine: FLD 3e37; first node (in sorted order) with fwd < best. */
        size_t off_l   = offsets[last];
        float  end_f   = big;
        for (uint32_t k = 0; k < slots[last].n_cands; ++k) {
            uint32_t c = eng_order ? ord[off_l + k] : k;
            if (!valid[off_l + c]) continue;
            if (eng_float) {
                if (fwdf[off_l + c] < end_f) {
                    end_f    = fwdf[off_l + c];
                    end_best = (long double)end_f;
                    end_idx  = c;
                    end_have = 1;
                }
                continue;
            }
            long double v = fwd[off_l + c];
            if (!end_have || v < end_best) {
                end_best = v;
                end_idx  = c;
                end_have = 1;
            }
        }
    }
    if (!end_have) {
        free(offsets); free(fwd); free(predslot); free(predcidx); free(valid);
        free(fwd_c7c); free(fwd_c80); free(fwdf);
        return SPFY_E_OOB;
    }

    /* Backtrack along predslot/predcidx until we hit a source (where
     * predslot points back to itself). */
    if (out_path_slot && out_path_uid && out_path_len) {
        uint32_t cur_s = (uint32_t)last;
        uint32_t cur_c = end_idx;
        uint32_t      *tmp_s = malloc(n_slots * sizeof *tmp_s);
        uint32_t      *tmp_u = malloc(n_slots * sizeof *tmp_u);
        if (!tmp_s || !tmp_u) {
            free(tmp_s); free(tmp_u);
            free(offsets); free(fwd); free(predslot); free(predcidx); free(valid);
            free(fwd_c7c); free(fwd_c80); free(fwdf);
            return SPFY_E_NOMEM;
        }
        uint32_t hops = 0;
        for (;;) {
            tmp_s[hops] = cur_s;
            tmp_u[hops] = slots[cur_s].cands[cur_c];
            ++hops;
            if (hops > n_slots) break;
            uint32_t ps = predslot[offsets[cur_s] + cur_c];
            uint32_t pc = predcidx[offsets[cur_s] + cur_c];
            if (ps == cur_s) break;
            cur_s = ps;
            cur_c = pc;
        }
        for (uint32_t i = 0; i < hops; ++i) {
            out_path_slot[i] = tmp_s[hops - 1 - i];
            out_path_uid [i] = tmp_u[hops - 1 - i];
        }
        *out_path_len = hops;
        free(tmp_s); free(tmp_u);
    }
    if (out_total_cost) *out_total_cost = (float)end_best;

    free(offsets); free(fwd); free(predslot); free(predcidx); free(valid);
    free(fwd_c7c); free(fwd_c80); free(fwdf);
    return SPFY_OK;
}
