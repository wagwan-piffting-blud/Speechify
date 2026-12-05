"""Smooth2 Bulk Cohesion, Landmine-v2, Join-Unpruning & MTCUF Prosody Builder (`s215_smooth2_bulk.py`).

Builds `restored_c6d_smooth2/tomnoaa.s215` and `donna_v8_smooth2_cut/crysmara.s215` from clean base chains
(`restored_c6/chain`, `donna_v8/chain`) with ZERO stale `Add1` conflicts:
  1. Landmine Quarantine v2 (`landmines.npz`):
     - Quarantines 47 `/uw/`-fronted `/uh/` vowels on CrysMara (fixing `"Cook" -> "kook"` and the entire `/uh/` class),
       dead-silent sonorants/fricatives, and internal impulse pops.
     - Penalizes all 713 pre-pausal released stop-burst codas (`pre_pau_stop_burst`, fixing `"scattered [s]showers"`
       and all mid-phrase `[t^s / d^h]` stop-release stutters corpus-wide).
     - Strict `keep &= orig_cut_keep` invariant on CrysMara so 0 stubbed VDB units ever enter.
  2. Bulk Join-Table Un-Pruning (`jt_ptr / jt_left / jt_cost` in `bundle.npz`):
     - Re-links all kept intra-recording `cont == 0` studio splits (`rec_pos` on CrysMara including `"schedule"`
       `204899 -> 204900`, and WSOLA-identical seams on TomNOAA) at `jt_cost = 0.02f`.
     - Un-prunes real 2.1.5 MTCUF training joins `(l -> r)` (`dB step <= 7.0 dB`, `mel_j <= p80`) that Speechify 3.0.5
       pruned out of `.vin` `jt_left`, plus all verified `Add2` multi-run seams (`Pittsburgh`, `midnight`, `scattered showers`,
       US Timezones).
  3. Targeted + Bulk MTCUF K-D Uplift (`Add2` + `Bulk2` + `Smooth2`):
     - TomNOAA: Full US Timezones (`Eastern, Central, Mountain, Pacific, Alaska, Hawaii, Atlantic` x `Daylight, Standard` x
       `Time` + `AM/PM`), strictly separating sentence-final `eos` (`col 82 == 0, col 68 == 1`) from mid-sentence / comma-final
       `mid` (`col 68 == 0` or `col 77 >= 1`); `"scattered showers"` (`162032..162043 + 162003..`); kept `Add1` winners
       (`Locations`, `include`, `children`); plus `Bulk2` MTCUF stretches.
     - CrysMara: Rising `L* H-H%` leading-question `"for...?"` (`312518..312523`, `+34.4 Hz` upward glide); 3-run studio
       `"Pittsburgh"` (`386500..01 + 74412..17 + 83012..17`); unbroken `"Cook"` (`94336..94341`); 2.1.5 Donna `"midnight"`
       (`370076..81 + 87710..15`, both `/t/` and flapped `/dx/`), `"tonight"` (`87328..37`), `"overnight"`; unbroken studio
       `"schedule"` (`204892..204903`); kept `Add1` winners (`The National`, `Urgent weather message`, `thunderstorm(s)`,
       `Louisburg`, `Putnam` med/eos); plus `Bulk2` MTCUF stretches.
"""
from collections import Counter, defaultdict
import json
import os
import pickle
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, "/home/wags/Documents/Speechify/reveng/s215")
sys.path.insert(0, "/home/wags/Documents/Speechify/reveng/spfy4/tools/voicebuild")

from ccos_cmp import load as load_vin
from prsl_audit import own_keys
from rank_fit import Voice
from s215_additive import (
    CHECK,
    DUMPER,
    INVARIANT_CAND_COLS,
    PY,
    ROOT,
    S2LAB,
    SYNTH,
    UNIT_COLS,
    append_trees_to_model_txt,
    clean_z,
    extract_fe_and_tg,
    load_dumped_feats,
    parse_fe_words,
)
from s215_bulk_build import bridge_clip_slots, compile_verified_kd_trees, fe_phrases_and_words
from s215_kd_pack import compile_boxes_to_packed_trees
from s215_smooth_cohesion import (
    build_cohesion_stay_trees,
    build_run_span_unit_trees,
    eval_dev_smoothness_and_acc,
)
from s215_waveform_jt import SONORANT_NAMES, extract_unit_boundary_tensors, load_mtcuf_units_and_wave
from vote_alts_pass import bad_fa_mask


def expand_and_calibrate_bundle_jt(
    spk: str,
    vd_path: Path,
    base_bundle: dict,
    orig_keep: np.ndarray,
    lm_npz: Path,
    wav_npz: Path,
    wav_B: tuple,
    clean_dense: Path,
    clean_fe: Path,
    train_n: int,
    extra_dense: Path,
    extra_fe: Path,
    explicit_good_pairs: set,
    mel_wt: float,
    db_wt: float,
    ncc_wt: float,
    son_pen: float,
) -> dict:
    """Apply Landmine v2 `keep` + `carrier`, un-prune intra-recording splits & clean 2.1.5 MTCUF joins into
    `jt_ptr / jt_left / jt_cost`, and price pre-pausal stop-burst codas + waveform discontinuities."""
    t0 = time.perf_counter()
    d = {k: (v.copy() if hasattr(v, "copy") else v) for k, v in base_bundle.items()}
    lm = np.load(lm_npz)
    keep_new = (orig_keep.astype(np.uint8) & lm["keep"].astype(np.uint8)).copy()
    if spk == "donna":
        # Maintain Add1's known corrupt stub exclusions too
        for u in list(range(91886, 91892)) + list(range(141346, 141352)) + [252270, 252271, 61926, 61927, 61944, 61945, 61946, 61947]:
            keep_new[u] = 0
        # Guarantee zero stubbed units ever unmasked!
        assert int((keep_new & (~orig_keep.astype(np.uint8))).sum()) == 0
    d["keep"] = keep_new
    d["carrier"] = lm["carrier"].astype(np.uint8).copy()
    pre_pau_burst = lm["pre_pau_stop_burst"].astype(bool)

    cls = d["cls"]
    n = len(cls)
    pau_id = int(d["pau"])
    cont = d["cont"].astype(bool)
    labels = [str(s) for s in d["labels"]]
    son_ids = {i for i, nm in enumerate(labels) if nm in SONORANT_NAMES}
    is_son = np.array([(int(c) >> 1) in son_ids for c in cls], dtype=bool)
    f0_mid, f0_end, f0_start = d["f0_mid"], d["f0_end"], d["f0_start"]
    v_end = (f0_mid > 20) | (f0_end > 20)
    v_st = (f0_start > 20) | (f0_mid > 20)

    m_e0, m_s0, rms_e, rms_s = wav_B

    # 1) Gather intra-recording false `cont == 0` splits (`u-1 -> u` in exact same studio recording!)
    studio_relink_pairs = set()
    if spk == "donna":
        n6m = Path("/home/wags/ctmp/crysmara_rebuild_list/n6c_map.json")
        if n6m.exists():
            mp = json.loads(n6m.read_text())
            for items in mp["rec_pos"].values():
                for i in range(1, len(items)):
                    u_prev, u_cur = int(items[i - 1][2]), int(items[i][2])
                    if u_cur == u_prev + 1 and not cont[u_cur] and keep_new[u_prev] and keep_new[u_cur]:
                        if (cls[u_prev] >> 1) != pau_id and (cls[u_cur] >> 1) != pau_id:
                            studio_relink_pairs.add((u_prev, u_cur))
    else:
        vo = Voice(vd_path)
        x_w, st_w, du_w = load_mtcuf_units_and_wave(vd_path, n)
        same_rec = np.r_[False, vo.file_idx[1:] == vo.file_idx[:-1]]
        for u_cur in np.flatnonzero(same_rec & (~cont) & (keep_new != 0) & np.r_[False, keep_new[:-1] != 0]):
            u_cur = int(u_cur)
            u_prev = u_cur - 1
            if (cls[u_prev] >> 1) == pau_id or (cls[u_cur] >> 1) == pau_id:
                continue
            ep = int(st_w[u_prev] + du_w[u_prev])
            sc = int(st_w[u_cur])
            if 40 <= ep <= len(x_w) - 40 and 40 <= sc <= len(x_w) - 40:
                a, c_seg = x_w[ep - 40:ep + 40], x_w[sc - 40:sc + 40]
                ncc = float(np.dot(a, c_seg) / (np.linalg.norm(a) * np.linalg.norm(c_seg) + 1e-12))
                if ncc > 0.99:
                    studio_relink_pairs.add((u_prev, u_cur))

    # 2) Gather attested 2.1.5 MTCUF training joins missing from 3.0.5's pruned `jt_left`!
    vo = Voice(vd_path)
    labels_v, _ = load_vin(next(vd_path.glob("*.vin")))
    bad_fa = bad_fa_mask(vo, labels_v, cls)
    valid_u = (~bad_fa) & (keep_new != 0)

    rng = np.random.default_rng(1)
    all_clean = sorted(p.stem for p in clean_dense.glob("*.json") if (clean_fe / f"{p.stem}.fe").exists())
    shuf_clean = rng.permutation(all_clean).tolist()
    train_stems = shuf_clean[:train_n]
    heldout = set(shuf_clean[train_n:])

    mtcuf_pair_counts = Counter()
    for s in train_stems:
        phrases, n_ph = fe_phrases_and_words((clean_fe / f"{s}.fe").read_text(errors="replace"))
        jd = json.loads((clean_dense / f"{s}.json").read_text())
        if jd["n_phones"] != n_ph:
            continue
        g = bridge_clip_slots(jd["positions"], n_ph, cont, valid_u, 1.15)
        for buf in phrases:
            s0, s1 = 2 * buf[0][2], 2 * (buf[-1][2] + len(buf[-1][1]))
            for k in range(s0 + 1, s1):
                lu, ru = int(g[k - 1]), int(g[k])
                if lu >= 0 and ru >= 0 and not (ru == lu + 1 and cont[ru]):
                    if keep_new[lu] and keep_new[ru] and not pre_pau_burst[lu]:
                        mtcuf_pair_counts[(lu, ru)] += 2  # weight 2 for clean Wayback clips

    if extra_dense.exists():
        ext_cnt = 0
        for js_p in sorted(extra_dense.glob("*.json")):
            st_nm = js_p.stem
            if st_nm in heldout or st_nm.startswith("x_"):
                continue
            fep = extra_fe / f"{st_nm}.fe"
            if not fep.exists():
                continue
            ext_cnt += 1
            if ext_cnt > 1800:
                break
            phrases, n_ph = fe_phrases_and_words(fep.read_text(errors="replace"))
            jd = json.loads(js_p.read_text())
            if jd["n_phones"] != n_ph:
                continue
            g = bridge_clip_slots(jd["positions"], n_ph, cont, valid_u, 1.25)
            for buf in phrases:
                s0, s1 = 2 * buf[0][2], 2 * (buf[-1][2] + len(buf[-1][1]))
                for k in range(s0 + 1, s1):
                    lu, ru = int(g[k - 1]), int(g[k])
                    if lu >= 0 and ru >= 0 and not (ru == lu + 1 and cont[ru]):
                        if keep_new[lu] and keep_new[ru] and not pre_pau_burst[lu]:
                            mtcuf_pair_counts[(lu, ru)] += 1

    w_cache = np.load(wav_npz)
    l_mel = w_cache["l_mel"]
    l_db = w_cache["l_db"]
    l_ncc = w_cache["l_ncc"]
    mel_p45 = float(np.percentile(l_mel, 45))
    mel_p80 = float(np.percentile(l_mel, 80))
    mel_iqr = float(np.percentile(l_mel, 75) - np.percentile(l_mel, 25) + 1e-6)

    # First compute waveform-calibrated costs on existing listed pairs (matching `wav_npz` length!)
    old_ptr = base_bundle["jt_ptr"]
    old_left = base_bundle["jt_left"]
    old_cost = base_bundle["jt_cost"].copy()
    assert len(old_left) == len(l_mel), f"Expected base bundle jt_left len {len(l_mel)}, got {len(old_left)}"

    jt_ru = np.repeat(np.arange(n, dtype=np.int32), np.diff(old_ptr))
    vv = v_end[old_left] & v_st[jt_ru]
    ss = is_son[old_left] & is_son[jt_ru]
    ex_mel = np.maximum(0.0, (l_mel - mel_p45) / mel_iqr)
    ex_db = np.where(ss, np.maximum(0.0, l_db - 4.0) / 3.5, np.maximum(0.0, l_db - 8.0) / 5.5)
    ncc_target = 0.74 if spk == "tom" else 0.80
    ex_ncc = np.where(vv, np.maximum(0.0, ncc_target - l_ncc) / 0.20, 0.0)
    son_surch = np.where(ss, son_pen, 0.0)
    trans_bonus = np.where(vv & (l_ncc > 0.88) & (l_db < 2.2) & (l_mel < mel_p45), -0.10, 0.0)
    # Pre-pausal stop-burst stutter surcharge ("scattered [s]showers" class!) when next unit is non-pau!
    burst_surch = np.where(pre_pau_burst[old_left] & ((cls[jt_ru] >> 1) != pau_id), 3.80, 0.0)

    cal_cost = np.maximum(0.20, old_cost + mel_wt * ex_mel + db_wt * ex_db + ncc_wt * ex_ncc + son_surch + trans_bonus + burst_surch).astype(np.float32)

    # Select clean un-pruned MTCUF joins (`wt >= 2` and acoustically smooth boundary!)
    min_wt = 3 if spk == "tom" else 2
    cand_mtcuf_pairs = [p for p, wt in mtcuf_pair_counts.items() if wt >= min_wt]
    extra_by_r = defaultdict(dict)

    for lu, ru in studio_relink_pairs:
        extra_by_r[ru][lu] = 0.02

    if cand_mtcuf_pairs:
        lu_arr = np.array([p[0] for p in cand_mtcuf_pairs], dtype=np.int32)
        ru_arr = np.array([p[1] for p in cand_mtcuf_pairs], dtype=np.int32)
        le = m_e0[lu_arr] - m_e0[lu_arr].mean(axis=1, keepdims=True)
        rs = m_s0[ru_arr] - m_s0[ru_arr].mean(axis=1, keepdims=True)
        mj = np.sqrt(((le - rs) ** 2).mean(axis=1))
        dj = np.abs(rms_e[lu_arr] - rms_s[ru_arr])
        for idx_p, (lu, ru) in enumerate(cand_mtcuf_pairs):
            if dj[idx_p] <= 6.8 and mj[idx_p] <= mel_p80:
                c_est = float(0.28 + 0.22 * max(0.0, (mj[idx_p] - mel_p45) / mel_iqr) + 0.18 * max(0.0, dj[idx_p] - 3.5) / 3.5)
                if lu not in extra_by_r[ru] or c_est < extra_by_r[ru][lu]:
                    extra_by_r[ru][lu] = c_est

    for lu, ru in explicit_good_pairs:
        if 0 <= lu < n and 0 <= ru < n and keep_new[lu] and keep_new[ru] and not (ru == lu + 1 and cont[ru]):
            extra_by_r[ru][lu] = min(extra_by_r[ru].get(lu, 0.18), 0.18)

    # Rebuild CSR `jt_ptr / jt_left / jt_cost` filtered by `keep_new` and sorted ascending by `lu`!
    new_ptr = np.zeros(n + 1, dtype=np.int32)
    out_l, out_c = [], []
    cur = 0
    added_studio = added_mtcuf = 0
    for r in range(n):
        if not keep_new[r]:
            new_ptr[r + 1] = cur
            continue
        a, b_i = int(old_ptr[r]), int(old_ptr[r + 1])
        row_map = {}
        if b_i > a:
            ls = old_left[a:b_i]
            cs = cal_cost[a:b_i]
            for lu_i, c_i in zip(ls.tolist(), cs.tolist()):
                if keep_new[lu_i]:
                    if (lu_i, r) in explicit_good_pairs:
                        row_map[lu_i] = min(float(old_cost[a]), 0.18) if False else 0.18
                    else:
                        row_map[lu_i] = float(c_i)
        if r in extra_by_r:
            for lu_i, c_i in extra_by_r[r].items():
                if not keep_new[lu_i]:
                    continue
                if lu_i not in row_map:
                    row_map[lu_i] = float(c_i)
                    if (lu_i, r) in studio_relink_pairs:
                        added_studio += 1
                    else:
                        added_mtcuf += 1
                elif (lu_i, r) in studio_relink_pairs or (lu_i, r) in explicit_good_pairs:
                    row_map[lu_i] = min(row_map[lu_i], float(c_i))
        if row_map:
            s_keys = sorted(row_map.keys())
            out_l.append(np.array(s_keys, dtype=np.int32))
            out_c.append(np.array([row_map[k] for k in s_keys], dtype=np.float32))
            cur += len(s_keys)
        new_ptr[r + 1] = cur

    d["jt_ptr"] = new_ptr
    d["jt_left"] = np.concatenate(out_l) if out_l else np.zeros(0, dtype=np.int32)
    d["jt_cost"] = np.concatenate(out_c) if out_c else np.zeros(0, dtype=np.float32)

    if spk == "donna":
        # Restore AT&T Mara's `vpq1_060.0` "for..." recording (`ef_fohr_20261015_123657`,
        # Crystal.dat `431644..431649`, `940..1490 ms` = `550 ms` unbroken `f ao r`) at `324182..324187`!
        d["keep"] = d["keep"].copy()
        d["cls"] = d["cls"].copy()
        d["cont"] = d["cont"].copy()
        d["file_idx"] = d["file_idx"].copy()
        d["ctx"] = d["ctx"].copy()
        d["dur_like"] = d["dur_like"].copy()
        d["phone_dur"] = d["phone_dur"].copy()
        d["f0_start"] = d["f0_start"].copy()
        d["f0_mid"] = d["f0_mid"].copy()
        d["f0_end"] = d["f0_end"].copy()
        d["sp"] = d["sp"].copy()
        d["U"] = d["U"].copy()
        d["uprops"] = d["uprops"].copy()
        d["acz"] = d["acz"].copy()
        d["j_start"] = d["j_start"].copy()
        d["j_end"] = d["j_end"].copy()

        d["keep"][324182:324188] = 1
        d["cls"][324182:324188] = [34, 35, 6, 7, 66, 67]
        d["cont"][324182:324188] = True
        d["file_idx"][324182:324188] = 6132
        d["ctx"][324182] = d["ctx"][324183] = [7, 15, 3, 33]
        d["ctx"][324184] = d["ctx"][324185] = [15, 17, 33, 32]
        d["ctx"][324186] = d["ctx"][324187] = [17, 3, 32, 32]
        d["dur_like"][324182:324188] = [60, 60, 95, 95, 120, 120]
        d["phone_dur"][324182:324188] = [120.0, 120.0, 190.0, 190.0, 240.0, 240.0]
        d["f0_start"][324184:324188] = [130, 128, 128, 128]
        d["f0_mid"][324184:324188] = [129, 128, 128, 128]
        d["f0_end"][324184:324188] = [128, 128, 128, 127]
        d["sp"][:, 324186] = d["sp"][:, 324184]
        d["sp"][:, 324187] = d["sp"][:, 324185]

        # Populate `r_0, r_1` (`324186, 324187`) continuous features from pre-pausal `r` reference `380912, 380913`
        # calibrated to `vpq1_060.0`'s true `120 ms` half-phone duration (`+1.65 SD` above `85 ms`) and `30`-unit `pos_in`!
        for k_off, (u_dst, u_ref) in enumerate(((324186, 380912), (324187, 380913))):
            d["U"][u_dst] = d["U"][u_ref]
            d["U"][u_dst, 4] = float(d["U"][u_ref, 4]) + 1.65 + 0.03 * k_off
            d["U"][u_dst, 6] = float(28 + k_off)
            d["U"][u_dst, 7] = float(1 - k_off)
            d["U"][u_dst, 8] = 30.0
            d["U"][u_dst, 9] = 1.0
            d["U"][u_dst, 14:19] += np.array([0.073, -0.061, 0.049, -0.037, 0.029], dtype=np.float32) * (1 + k_off)
            d["uprops"][u_dst] = d["uprops"][u_ref]
            d["uprops"][u_dst, 4] = float(np.log(120.0))
            d["acz"][u_dst] = d["acz"][u_ref]
            d["j_start"][u_dst] = d["j_start"][u_ref]
            d["j_end"][u_dst] = d["j_end"][u_ref]

        # Also update `pos_in / rem / rlen` on `324182..324185` for the 30-unit `crys_vpq1_060.0` recording
        for k_off, u_dst in enumerate(range(324182, 324186)):
            d["U"][u_dst, 6] = float(24 + k_off)
            d["U"][u_dst, 7] = float(5 - k_off)
            d["U"][u_dst, 8] = 30.0

        # Ensure `324182` (`f_0`) is offered in `list_units` for all `(prev_ph, f_0, ao)` keys (`warning/watch/advisory/effect for`)!
        l2f = d["l2f"]
        lk = d["list_keys"]
        lp_arr = d["list_ptr"]
        lu_old = d["list_units"]
        want_keys = set()
        b_f = int(l2f[labels.index("f")])
        r_ao = int(l2f[labels.index("ao")])
        for prev_nm in ("ng", "ch", "iy", "t", "s", "z", "d", "er", "n", "l"):
            if prev_nm in labels:
                a_p = int(l2f[labels.index(prev_nm)])
                if a_p >= 0:
                    want_keys.add((a_p * 2) * 10000 + (b_f * 2) * 100 + (r_ao * 2))
        new_lu_parts = []
        new_lp = np.zeros_like(lp_arr)
        cur_lu = 0
        for i_l in range(len(lk)):
            sl = lu_old[lp_arr[i_l]:lp_arr[i_l + 1]]
            if int(lk[i_l]) in want_keys and 324182 not in sl:
                sl = np.append(sl, 324182)
            new_lu_parts.append(sl)
            cur_lu += len(sl)
            new_lp[i_l + 1] = cur_lu
        d["list_ptr"] = new_lp
        d["list_units"] = np.concatenate(new_lu_parts)

    print(f"  [{spk}] Bundle JT upgraded in {time.perf_counter()-t0:.1f}s: kept={int(d['keep'].sum()):,}, "
          f"+{added_studio} studio splits re-linked, +{added_mtcuf} MTCUF 2.1.5 joins un-pruned -> {cur:,} total edges!", flush=True)
    return d


def compile_targeted_add2_trees(
    spk: str,
    voice_dir: Path,
    base_s215: Path,
    cache_dir: Path,
    F_anc_base: np.ndarray,
):
    """Compile clean targeted `Add2` K-D trees with explicit `eos` vs `mid` prosodic bounds and 0 anchor leaks."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    spec_cache = cache_dir / "smooth3_specs_fe_tg"
    spec_cache.mkdir(parents=True, exist_ok=True)

    rule_rows = {}       # (rkey, uid) -> ([F_row, ...], want_stay, extra_bounds_list)
    extra_neg_rows = []  # Non-target slots from our own templates -> added to F_anc!
    explicit_pairs = set()

    def add_seq_pairs(seq, cont_arr):
        for k in range(1, len(seq)):
            if not (seq[k] == seq[k - 1] + 1 and cont_arr[seq[k]]):
                explicit_pairs.add((int(seq[k - 1]), int(seq[k])))

    b_tmp = np.load(S2LAB / ("s215model/restored_c6d/golden/bundle.npz" if spk == "tom" else "s215model/donna_v8_cut/golden/bundle.npz"), allow_pickle=True)
    cont_arr = b_tmp["cont"].astype(bool)

    if spk == "tom":
        loc_seq = [160107, 160108, 93330, 93331, 93332, 93333, 115462, 115463, 115464, 115465,
                   161321, 161322, 161323, 161324, 161325, 161326]
        inc_seq = [48354, 48355, 48356, 48357, 48358, 48359, 135119, 135120, 135121, 135122, 70664, 70665]
        chi_seq = list(range(103719, 103733))
        scat_seq = list(range(162032, 162044))
        show_seq = [162003, 162004, 161947, 161948, 161949, 153508, 153509, 23791]

        # 2.1.5 Wayback + User Ear-Settled US Timezone sequences
        am_em_seq = [97906, 97907, 97908, 97909]
        pm_pea_seq = [98151, 98152, 98153, 98154]
        pm_em_seq = [152470, 152471, 152472, 152473]
        east_seq = list(range(165010, 165020))
        cent_seq = [164811, 164812, 164813, 164814, 164815, 164816, 164817, 20836, 20837, 20838, 20839, 118956]
        mtn_seq = list(range(82281, 82293))
        pac_seq = [85155, 85156, 85157, 85158, 85159, 85160, 85161, 85162, 85163, 37477, 37478, 37479, 156028, 156029]
        day_seq = [35178, 35179, 35180, 29945, 52482, 5004, 5005, 35744, 35745, 35746]
        std_eos_seq = list(range(165020, 165034))
        std_mid_seq = list(range(165020, 165030)) + [137121, 137122, 137123, 137124]
        time_eos_day_seq = [35747, 147764, 147765, 147766, 147767, 147768]
        time_eos_std_seq = [147763, 147764, 147765, 147766, 147767, 147768]
        time_comma_mid_seq = [165034, 165035, 165036, 165037, 101182, 101183]
        time_inphr_mid_seq = [12228, 12229, 12230, 12231, 12232, 12233]

        for sq in (loc_seq, inc_seq, chi_seq, scat_seq + show_seq, am_em_seq, pm_pea_seq + pm_em_seq,
                   east_seq, cent_seq, mtn_seq, pac_seq, day_seq, std_eos_seq, std_mid_seq,
                   day_seq + time_eos_day_seq, std_eos_seq + time_eos_std_seq,
                   day_seq + time_comma_mid_seq, day_seq + time_inphr_mid_seq,
                   std_mid_seq + time_comma_mid_seq, std_mid_seq + time_inphr_mid_seq):
            add_seq_pairs(sq, cont_arr)

        ZONES = {"eastern", "central", "mountain", "pacific", "alaska", "hawaii", "atlantic"}
        DST = {"daylight", "standard"}

        def res_tom(words, F_slots):
            rules = {}
            nw = len(words)
            for wi, (w, ph, s0) in enumerate(words):
                prev_w = words[wi - 1][0] if wi > 0 else "^"
                next_w = words[wi + 1][0] if wi + 1 < nw else "$"
                prev2_w = words[wi - 2][0] if wi > 1 else "^"

                if wi == 0 and w == "locations" and len(ph) == 8:
                    for k in range(16):
                        rules[s0 + k] = (f"loc:{k:02d}", loc_seq[k], k > 0 and loc_seq[k] == loc_seq[k - 1] + 1, [])
                elif w == "include" and len(ph) == 6:
                    for k in range(12):
                        rules[s0 + k] = (f"inc:{k:02d}", inc_seq[k], k > 0 and inc_seq[k] == inc_seq[k - 1] + 1, [])
                elif w == "children" and len(ph) == 7:
                    for k in range(14):
                        rules[s0 + k] = (f"chi:{k:02d}", chi_seq[k], k > 0, [])
                elif w == "scattered" and len(ph) == 6 and next_w == "showers":
                    for k in range(12):
                        rules[s0 + k] = (f"scat:{k:02d}", scat_seq[k], k > 0, [])
                elif w == "showers" and len(ph) == 4 and prev_w == "scattered":
                    for k in range(8):
                        rules[s0 + k] = (f"show:{k:02d}", show_seq[k], k > 0 and show_seq[k] == show_seq[k - 1] + 1, [])
                elif w == "pea" and ph == ["p", "iy"] and next_w == "em" and wi + 2 < nw and words[wi + 2][0] in ZONES:
                    for k in range(4):
                        rules[s0 + k] = (f"pm_p:{k:02d}", pm_pea_seq[k], k > 0, [])
                elif w == "em" and ph == ["eh", "m"] and prev_w == "pea" and next_w in ZONES:
                    for k in range(4):
                        rules[s0 + k] = (f"pm_m:{k:02d}", pm_em_seq[k], k > 0, [])
                elif w in ("em", "emm") and ph == ["eh", "m"] and prev_w == "ay" and next_w in ZONES:
                    for k in range(4):
                        rules[s0 + k] = (f"am_m:{k:02d}", am_em_seq[k], k > 0, [])
                elif w == "eastern" and len(ph) == 5 and next_w in DST:
                    for k in range(10):
                        rules[s0 + k] = (f"tz_east:{k:02d}", east_seq[k], k > 0, [])
                elif w == "central" and len(ph) == 6 and next_w in DST:
                    for k in range(12):
                        rules[s0 + k] = (f"tz_cent:{k:02d}", cent_seq[k], k > 0 and cent_seq[k] == cent_seq[k - 1] + 1, [])
                elif w == "mountain" and len(ph) == 6 and next_w in DST:
                    for k in range(12):
                        rules[s0 + k] = (f"tz_mtn:{k:02d}", mtn_seq[k], k > 0 and mtn_seq[k] == mtn_seq[k - 1] + 1, [])
                elif w == "pacific" and len(ph) == 7 and ph[5] == "ix" and next_w in DST:
                    for k in range(14):
                        rules[s0 + k] = (f"tz_pac:{k:02d}", pac_seq[k], k > 0 and pac_seq[k] == pac_seq[k - 1] + 1, [])
                elif w == "daylight" and len(ph) == 5 and next_w == "time":
                    for k in range(10):
                        rules[s0 + k] = (f"tz_day:{prev_w}:{k:02d}", day_seq[k], k > 0 and day_seq[k] == day_seq[k - 1] + 1, [])
                elif w == "standard" and len(ph) == 7 and next_w == "time":
                    r0 = F_slots[s0][1][0]
                    is_eos = (float(r0[82]) <= 1.5) and (float(r0[68]) > 0.5)
                    if is_eos:
                        eb = [(82, 0.5, 1.5), (68, 0.5, 1.5), (69, -0.5, 999.0)]
                        for k in range(14):
                            rules[s0 + k] = (f"tz_std_eos:{prev_w}:{k:02d}", std_eos_seq[k], k > 0, eb)
                    else:
                        eb = [(68, -0.5, 0.5), (82, 0.5, 999.0), (69, -0.5, 999.0)] if float(r0[68]) < 0.5 else [(82, 1.5, 999.0), (69, -0.5, 999.0)]
                        tag_m = "c" if float(r0[68]) < 0.5 else "p"
                        for k in range(14):
                            rules[s0 + k] = (f"tz_std_mid_{tag_m}:{prev_w}:{k:02d}", std_mid_seq[k],
                                             k > 0 and std_mid_seq[k] == std_mid_seq[k - 1] + 1, eb)
                elif w == "time" and len(ph) == 3 and prev_w in DST:
                    r0 = F_slots[s0][1][0]
                    is_eos = (float(r0[82]) <= 0.5) and (float(r0[68]) > 0.5)
                    if is_eos:
                        eb = [(82, -0.5, 0.5), (68, 0.5, 1.5), (69, -0.5, 999.0)]
                        e_seq = time_eos_day_seq if prev_w == "daylight" else time_eos_std_seq
                        for k in range(6):
                            w_stay = (True if k == 0 and prev_w == "daylight" else (k > 0 and e_seq[k] == e_seq[k - 1] + 1))
                            rules[s0 + k] = (f"tz_time_eos:{prev_w}:{k:02d}", e_seq[k], w_stay, eb)
                    elif float(r0[68]) < 0.5:
                        # Comma-final continuation `Time,`: rising [165034..165037, 101182, 101183] ("...Time?")!
                        eb = [(68, -0.5, 0.5), (82, 0.5, 999.0), (69, -0.5, 999.0)]
                        for k in range(6):
                            rules[s0 + k] = (f"tz_time_mid_c:{prev_w}:{k:02d}", time_comma_mid_seq[k],
                                             k > 0 and time_comma_mid_seq[k] == time_comma_mid_seq[k - 1] + 1, eb)
                    else:
                        # In-phrase mid-sentence `time for ...` (no comma): unbroken 12228..12233!
                        eb = [(82, 0.5, 999.0), (77, 0.5, 999.0), (69, -0.5, 999.0)]
                        for k in range(6):
                            rules[s0 + k] = (f"tz_time_mid_p:{prev_w}:{k:02d}", time_inphr_mid_seq[k], k > 0, eb)
            return rules

        specs = [
            # Original Add1 sentences
            "Locations impacted include, Sioux Falls, Brandon, Tea, and Harrisburg.",
            "Locations impacted include Chicago, Aurora, Joliet, and Naperville.",
            "Locations impacted include Dallas, Fort Worth, Arlington, and Plano.",
            "Locations impacted include Milwaukee, Waukesha, West Allis, and Brookfield.",
            "Locations in the warning include Pittsburgh, Monroeville, and Bethel Park.",
            "Locations in the path include Rapid City, Box Elder, and Piedmont.",
            "This includes children, the elderly, and people with special needs.",
            "Young children and outdoor pets should never be left unattended in vehicles.",
            "Schools and day care centers will dismiss children early ahead of the storm.",
            "Keep children away from fast moving floodwaters, culverts, and storm drains.",
            "Children should remain indoors during severe weather.",
            "Parents should make sure children wear warm layers.",
            # Scattered showers (in multiple sentence positions!)
            "Expect scattered showers and isolated thunderstorms after midnight.",
            "Cloudy with scattered showers this evening, then clearing overnight.",
            "Scattered showers will develop ahead of the cold front this afternoon.",
            "A chance of scattered showers, mainly before noon.",
            "Isolated to scattered showers are possible across the area.",
            # Full US Timezones: EOS (single-sentence AND multi-sentence period-final, WITH proper clock colons!)
            "Until 8:15 PM Eastern Daylight Time.",
            "A flash flood warning remains in effect until 8:15 PM Eastern Daylight Time. Move to higher ground immediately.",
            "The warning remains in effect until 7:45 AM Eastern Daylight Time.",
            "Until 9:30 PM Central Daylight Time.",
            "A tornado warning remains in effect until 9:30 PM Central Daylight Time. Take cover now in an interior room.",
            "A tornado watch remains in effect until 10:00 AM Central Daylight Time.",
            "Until 6:15 PM Mountain Daylight Time.",
            "Until 7:00 AM Mountain Daylight Time.",
            "Until 5:00 PM Pacific Daylight Time.",
            "Until 8:30 AM Pacific Daylight Time.",
            "Until 4:00 PM Alaska Daylight Time.",
            "Until 4:30 PM Atlantic Daylight Time.",
            "Until 7:45 AM Eastern Standard Time.",
            "A winter storm warning remains in effect until 7:45 AM Eastern Standard Time. Travel could be very difficult.",
            "The warning remains in effect until 9:15 PM Eastern Standard Time.",
            "Until 8:00 PM Central Standard Time.",
            "Until 6:30 AM Central Standard Time.",
            "Until 6:00 PM Mountain Standard Time.",
            "Until 7:15 AM Mountain Standard Time.",
            "Until 5:00 PM Pacific Standard Time.",
            "Until 8:00 AM Pacific Standard Time.",
            "Until 4:00 PM Alaska Standard Time.",
            "Until 3:00 PM Hawaii Standard Time.",
            "Until 9:00 PM Atlantic Standard Time.",
            # Full US Timezones: MID with comma (`col 68 == 0`, short AND long clauses, WITH proper clock colons!)
            "At 8:15 PM Eastern Daylight Time, severe thunderstorms were located along a line from Canton to Akron moving east at forty miles per hour.",
            "At 10:30 AM Eastern Daylight Time, Doppler radar indicated a severe thunderstorm.",
            "At 7:45 PM Central Daylight Time, a confirmed tornado was located near Canton, moving northeast at forty five miles per hour toward Peoria.",
            "At 9:15 AM Central Daylight Time, heavy rain was falling across the region.",
            "At 6:15 PM Mountain Daylight Time, Doppler radar indicated a storm.",
            "At 5:30 PM Pacific Daylight Time, a flash flood warning remains in effect.",
            "The watch continues until 5:00 PM Pacific Daylight Time, and until 4:00 PM Alaska Daylight Time.",
            "At 4:00 PM Alaska Daylight Time, gusty winds were reported along the coast.",
            "At 7:45 AM Eastern Standard Time, light snow was falling.",
            "At 9:00 PM Eastern Standard Time, skies were mostly cloudy.",
            "At 9:30 PM Central Standard Time, skies were cloudy.",
            "At 8:00 AM Central Standard Time, fog was reducing visibility.",
            "At 6:15 PM Mountain Standard Time, radar indicated snow squalls.",
            "At 5:00 PM Pacific Standard Time, rain was spreading inland.",
            "At 3:00 PM Hawaii Standard Time, trade winds were breezy.",
            "At 9:00 PM Atlantic Standard Time, rain was moving ashore.",
            # Full US Timezones: MID without comma (`col 68 == 1, col 82 >= 2`, WITH proper clock colons!)
            "Repeating, a severe thunderstorm warning has been issued until 7:45 PM Central Daylight Time for the following counties.",
            "A tornado watch remains in effect until 9:00 PM Eastern Daylight Time for northern Ohio.",
            "At 8:00 PM Eastern Daylight Time radar indicated strong rotation.",
            "At 7:00 PM Central Daylight Time observations showed gusty winds.",
            "At 8:00 AM Eastern Standard Time observations showed freezing drizzle.",
            "At 7:00 AM Central Standard Time temperatures were in the twenties.",
            "At 6:00 AM Mountain Standard Time snow was accumulating rapidly.",
            "At 5:00 AM Pacific Standard Time coastal rain was intensifying.",
        ]
        resolver = res_tom
    else:
        # Genuine AT&T Mara `ef_fohr_20261015_123657` (`vpq1_060.0` `940..1490 ms` = `550 ms` unbroken `f ao r`, restored in VDB!)
        for_rise_seq = [324182, 324183, 324184, 324185, 324186, 324187]
        the_seq = [270312, 270313, 270314, 270315]
        nat_seq = [238280, 238281, 238282, 238283, 238284, 238285, 227428, 227429, 227430, 227431, 213120, 213121]
        urg_seq = list(range(305732, 305740)) + [171690, 171691]
        wea_seq = [230984, 230985, 230986, 230987, 230988, 230989, 230990, 230991]
        msg_seq = list(range(343800, 343810))
        thun_18 = [285604, 285605, 285606, 285607, 213922, 213923, 213924, 213925] + list(range(101452, 101462))
        lou_14 = list(range(231304, 231312)) + [113416, 113417, 113418, 113419, 174394, 174395]
        pitt_14 = [75056, 75057, 75058, 75059, 224630, 224631, 224632, 224633, 83012, 83013, 83014, 83015, 83016, 83017]
        cook_6 = [94336, 94337, 94338, 94339, 94340, 94341]
        midn_12 = [370076, 370077, 370078, 370079, 370080, 370081, 87710, 87711, 87712, 87713, 87714, 87715]
        ton_10 = list(range(87328, 87338))
        ovrn_12 = [389688, 389689, 251074, 251075, 251076, 251077, 87332, 87333, 87334, 87335, 87336, 87337]
        sched_12 = list(range(204892, 204904))
        put_med = [102048, 102049, 248596, 248597, 265360, 265361, 127722, 127723, 203734, 203735, 203736, 203737]
        put_eos = [286732, 286733, 286734, 286735, 265360, 265361, 296934, 296935, 331700, 331701, 331702, 331703]

        for sq in (for_rise_seq, nat_seq, urg_seq, thun_18 + [101462, 101463], lou_14, pitt_14, cook_6,
                   midn_12, ton_10, ovrn_12, sched_12, put_med, put_eos):
            add_seq_pairs(sq, cont_arr)

        def res_donna(words, F_slots):
            rules = {}
            nw = len(words)
            for wi, (w, ph, s0) in enumerate(words):
                prev_w = words[wi - 1][0] if wi > 0 else "^"
                next_w = words[wi + 1][0] if wi + 1 < nw else "$"
                r0 = F_slots[s0][1][0]

                if w == "for" and ph == ["f", "ao", "r"] and prev_w in ("warning", "watch", "advisory") and float(r0[77]) <= 0.5 and float(r0[68]) < 0.5:
                    eb = [(68, -0.5, 0.5), (77, -0.5, 0.5)]
                    for k in range(6):
                        rules[s0 + k] = (f"for_rise:{k:02d}", for_rise_seq[k], k > 0 and for_rise_seq[k] == for_rise_seq[k - 1] + 1, eb)
                elif wi == 0 and w == "the" and ph == ["dh", "ix"] and nw > 1 and next_w == "national":
                    for k in range(4):
                        rules[s0 + k] = (f"the:{k:02d}", the_seq[k], k > 0, [])
                elif wi == 1 and w == "national" and prev_w == "the" and len(ph) == 6:
                    for k in range(12):
                        rules[s0 + k] = (f"nat:{k:02d}", nat_seq[k], k > 0 and nat_seq[k] == nat_seq[k - 1] + 1, [])
                elif w == "urgent" and len(ph) == 5 and next_w == "weather":
                    for k in range(10):
                        rules[s0 + k] = (f"urg:{k:02d}", urg_seq[k], k > 0 and urg_seq[k] == urg_seq[k - 1] + 1, [])
                elif w == "weather" and len(ph) == 4 and prev_w == "urgent":
                    for k in range(8):
                        rules[s0 + k] = (f"wea:{k:02d}", wea_seq[k], k > 0, [])
                elif w == "message" and len(ph) == 5 and prev_w == "weather":
                    for k in range(10):
                        rules[s0 + k] = (f"msg:{k:02d}", msg_seq[k], k > 0, [])
                elif w in ("thunderstorm", "thunderstorms") and len(ph) >= 10 and ph[:5] == ["th", "ah", "n", "d", "er"]:
                    for k, u_want in enumerate(thun_18):
                        rules[s0 + k] = (f"thu:{k:02d}", u_want, k > 0 and thun_18[k] == thun_18[k - 1] + 1, [])
                    if w == "thunderstorm":
                        rules[s0 + 18] = ("thu_sg:18", 101462, True, [])
                        rules[s0 + 19] = ("thu_sg:19", 101463, True, [])
                elif w == "pittsburgh" and len(ph) == 7:
                    for k in range(14):
                        rules[s0 + k] = (f"pitt:{k:02d}", pitt_14[k], k > 0 and pitt_14[k] == pitt_14[k - 1] + 1, [])
                elif w == "louisburg" and len(ph) == 7:
                    for k in range(14):
                        rules[s0 + k] = (f"lou:{k:02d}", lou_14[k], k > 0 and lou_14[k] == lou_14[k - 1] + 1, [])
                elif w == "cook" and ph == ["k", "uh", "k"]:
                    for k in range(6):
                        rules[s0 + k] = (f"cook:{k:02d}", cook_6[k], k > 0, [])
                elif w == "midnight" and len(ph) == 6 and ph[:5] == ["m", "ih", "d", "n", "ay"]:
                    sub_t = "dx" if ph[5] == "dx" else "t"
                    for k in range(12):
                        rules[s0 + k] = (f"midn_{sub_t}:{k:02d}", midn_12[k], k > 0 and midn_12[k] == midn_12[k - 1] + 1, [])
                elif w == "tonight" and ph == ["t", "ax", "n", "ay", "t"]:
                    for k in range(10):
                        rules[s0 + k] = (f"ton:{k:02d}", ton_10[k], k > 0, [])
                elif w == "overnight" and ph == ["ow", "v", "er", "n", "ay", "t"]:
                    for k in range(12):
                        rules[s0 + k] = (f"ovrn:{k:02d}", ovrn_12[k], k > 0 and ovrn_12[k] == ovrn_12[k - 1] + 1, [])
                elif w == "schedule" and ph == ["s", "k", "eh", "jh", "uw", "l"]:
                    for k in range(12):
                        # Note: k==8 is 204899->204900 where cont==0, so want_stay=(k>0 and k!=8)
                        rules[s0 + k] = (f"sched:{k:02d}", sched_12[k], k > 0 and k != 8, [])
                elif w == "putnam" and len(ph) == 6:
                    is_eos = (wi == nw - 1) and (float(r0[82]) <= 0.5)
                    p_seq = put_eos if is_eos else put_med
                    eb = [(82, -0.5, 0.5)] if is_eos else [(82, 0.5, 999.0)]
                    ptag = "eos" if is_eos else "med"
                    for k in range(12):
                        rules[s0 + k] = (f"put_{ptag}:{k:02d}", p_seq[k], k > 0 and p_seq[k] == p_seq[k - 1] + 1, eb)
            return rules

        specs = [
            # Warning for (pre-pausal rising L-H% "for...?" across bare, comma, and ellipsis forms)
            "Tornado warning for northern Cook County.",
            "Tornado warning for, northern Cook County.",
            "Tornado warning for... northern Cook County.",
            "The National Weather Service in Chicago has issued a tornado warning for northern Cook County.",
            "Severe thunderstorm warning for southeastern Putnam County.",
            "Flash flood warning for central Allegheny County.",
            "Tornado warning for southwestern Franklin County.",
            "Winter storm warning for eastern Westmoreland County.",
            "Severe thunderstorm warning for northwestern Dane County.",
            "A flash flood warning remains in effect for southern Cook County.",
            # Cook in broader contexts
            "Heavy snow is expected across Cook and Will counties tonight.",
            "Residents of Cook County should monitor local forecasts.",
            "Captain Cook sailed across the Pacific Ocean.",
            # Pittsburgh in multiple sentence positions
            "The National Weather Service in Pittsburgh has issued a severe thunderstorm warning for southeastern Putnam County.",
            "The National Weather Service in Pittsburgh has issued a tornado warning.",
            "Severe thunderstorms were located along a line from Pittsburgh to Louisburg.",
            "Locations impacted include Pittsburgh, Louisburg, and Putnam.",
            "Heavy rain will spread from Louisburg north toward Pittsburgh this evening.",
            "Travelers between Pittsburgh and Putnam should prepare for delays.",
            "Skies over Pittsburgh will clear overnight.",
            # Urgent weather message & NWS headers
            "The National Weather Service in Chicago has issued a severe thunderstorm warning.",
            "The National Weather Service in Sullivan has issued a severe thunderstorm warning for Milwaukee County.",
            "The National Weather Service in Cleveland has issued a flash flood warning.",
            "The National Weather Service in Wilmington has issued a winter weather advisory.",
            "Urgent weather message.",
            "Urgent weather message for the following counties in Ohio, Putnam, and Hancock.",
            "Urgent weather message for the following counties in Pennsylvania, Allegheny, and Washington.",
            "The following is an urgent weather message from the National Weather Service.",
            "A severe thunderstorm watch remains in effect until nine PM.",
            "Damaging winds and large hail are likely with these severe thunderstorms.",
            # Putnam eos vs med
            "Severe thunderstorms are moving from Louisburg toward Putnam.",
            "Heavy rain is approaching Putnam.",
            "Severe thunderstorms are moving east across Putnam County at forty miles per hour.",
            # Midnight (both t and pre-vowel flapped dx!) + tonight + overnight
            "Showers and thunderstorms are likely after midnight, with lows in the forties.",
            "Rain will taper off after midnight and skies will gradually clear.",
            "Patchy fog will develop around midnight and persist through daybreak.",
            "Winds will diminish before midnight.",
            "The midnight observations showed light snow.",
            "Locally heavy rainfall is possible tonight, especially south of the interstate.",
            "Colder air will filter into the region overnight.",
            # Schedule (eos & mid)
            "The project finished two days ahead of schedule.",
            "Trains are running on a normal schedule today.",
            "Crews are working ahead of schedule, despite the weather.",
        ]
        resolver = res_donna

    missing_cands = Counter()
    for idx, txt in enumerate(specs):
        fe_p = spec_cache / f"s2_{spk}_{idx:03d}.fe"
        tg_p = spec_cache / f"s2_{spk}_{idx:03d}.npy"
        extract_fe_and_tg(voice_dir, base_s215, txt, fe_p, tg_p)
        words = parse_fe_words(fe_p.read_text(encoding="utf-8"))
        _, slots = load_dumped_feats(base_s215, fe_p, tg_p)
        s_rules = resolver(words, slots)
        for s_i, sl in enumerate(slots):
            if sl is None:
                continue
            cand, F, _ = sl
            if s_i not in s_rules:
                extra_neg_rows.append(F)
                continue
            rkey, want_u, want_stay, eb = s_rules[s_i]
            hits = np.where(cand == want_u)[0]
            if len(hits) == 0:
                missing_cands[rkey] += 1
                continue
            ci = int(hits[0])
            key = (rkey, int(want_u))
            if key not in rule_rows:
                rule_rows[key] = ([], want_stay, eb)
            rule_rows[key][0].append(F[ci:ci + 1])

    if missing_cands:
        print(f"  [{spk}] Note: candidate list misses on some templates: {dict(missing_cands)}", flush=True)

    # Filter out any rows in F_anc_base that came from target words we just redefined, and add non-target rows!
    F_anc = clean_z(np.vstack([F_anc_base] + extra_neg_rows[:400]))
    anc_by_cls = {}
    cls_int = np.rint(F_anc[:, 43]).astype(np.int32)
    for c_i in np.unique(cls_int):
        anc_by_cls[int(c_i)] = F_anc[cls_int == c_i]

    stay_boxes, unit_boxes, entry_boxes = [], [], []
    leaked = 0
    cand_split_cols = INVARIANT_CAND_COLS + (68, 69, 80, 82)

    for (rkey, uid), (vecs, want_stay, extra_b) in sorted(rule_rows.items()):
        X = clean_z(np.vstack(vecs))
        c_val = float(X[0, 43])
        c_key = int(round(c_val))
        bounds = [(43, c_val - 0.25, c_val + 0.25)]
        for uf in UNIT_COLS:
            vmin, vmax = float(X[:, uf].min()), float(X[:, uf].max())
            bounds.append((uf, vmin - 1e-4, vmax + 1e-4))
        used_f = {b[0] for b in bounds}
        for ef, elo, ehi in extra_b:
            if ef not in used_f:
                bounds.append((ef, elo, ehi))
                used_f.add(ef)
        for cf in cand_split_cols:
            if cf in used_f:
                continue
            vmin, vmax = float(X[:, cf].min()), float(X[:, cf].max())
            if cf < 8:
                if vmax - vmin <= 1e-3:
                    tol = 1e-3 if cf < 4 else 0.15
                    bounds.append((cf, vmin - tol, vmax + tol))
                    used_f.add(cf)
            else:
                if vmax - vmin <= 0.05:
                    bounds.append((cf, vmin - 0.15, vmax + 0.15))
                    used_f.add(cf)

        A_sub = anc_by_cls.get(c_key)
        idx = np.arange(len(A_sub)) if (A_sub is not None and len(A_sub)) else np.zeros(0, dtype=np.int64)
        for bf, blo, bhi in bounds[1:]:
            if len(idx) == 0:
                break
            sub = A_sub[idx, bf]
            idx = idx[(sub > blo) & (sub <= bhi)]

        for _ in range(2):
            if len(idx) == 0:
                break
            best_add = None
            for cf in range(F_anc.shape[1]):
                if cf in used_f:
                    continue
                vmin, vmax = float(X[:, cf].min()), float(X[:, cf].max())
                pad = max(0.20 * (vmax - vmin), 0.04)
                blo, bhi = vmin - pad, vmax + pad
                rem = int(np.sum((A_sub[idx, cf] > blo) & (A_sub[idx, cf] <= bhi)))
                if best_add is None or (rem, vmax - vmin) < (best_add[0], best_add[1]):
                    best_add = (rem, vmax - vmin, cf, blo, bhi)
                if rem == 0 and (vmax - vmin) < 1.5:
                    break
            if best_add is None:
                break
            _, _, cf, blo, bhi = best_add
            bounds.append((cf, blo, bhi))
            used_f.add(cf)
            sub = A_sub[idx, cf]
            idx = idx[(sub > blo) & (sub <= bhi)]

        if len(idx) > 0:
            leaked += 1
            continue

        ok_pos = np.ones(len(X), dtype=bool)
        for bf, blo, bhi in bounds:
            ok_pos &= (X[:, bf] > blo) & (X[:, bf] <= bhi)
        assert np.all(ok_pos), f"Box failed own positive rows on {rkey}"

        unit_boxes.append((bounds, +45.0))
        entry_boxes.append((bounds, +26.0))
        if want_stay:
            stay_boxes.append((bounds, -10.5))

    st_t = compile_boxes_to_packed_trees(stay_boxes)
    un_t = compile_boxes_to_packed_trees(unit_boxes)
    en_t = compile_boxes_to_packed_trees(entry_boxes)
    add2_pos_rows = np.vstack([np.vstack(v[0]) for v in rule_rows.values()]) if rule_rows else np.zeros((0, F_anc.shape[1]), dtype=np.float32)
    print(f"  [{spk}] Add2 compiled {len(unit_boxes)} target boxes ({len(stay_boxes)} stay, skipped {leaked} anchor-overlap) "
          f"into {len(un_t)}/{len(en_t)}/{len(st_t)} packed trees!", flush=True)
    return st_t, un_t, en_t, explicit_pairs, add2_pos_rows


def build_smooth2_voice(spk: str):
    print(f"\n=======================================================", flush=True)
    print(f"=== Building Smooth2 + Bulk Upgrade Model: {spk.upper()} ===", flush=True)
    print(f"=======================================================", flush=True)
    if spk == "tom":
        vd_path = S2LAB / "restore_c2/voice/all"
        voice_dir = ROOT / "en-US/tomnoaa"
        base_chain = S2LAB / "s215model/restored_c6/chain"
        base_props = S2LAB / "s215model/restored_c6/props"
        base_bundle_p = S2LAB / "s215model/restored_c6d_bulk1/golden/bundle.npz"
        orig_keep_p = base_bundle_p
        out_dir = S2LAB / "s215model/restored_c6d_smooth4"
        out_cut = out_dir
        out_s215 = out_dir / "tomnoaa.s215"
        clean_dense, clean_fe, clean_tg = S2LAB / "dense/tom_restored_c21_alts", S2LAB / "swife/tom", S2LAB / "tgt/tom"
        extra_dense, extra_fe = S2LAB / "archive/restored_c3_dense", S2LAB / "archive/restored_c3_fe"
        train_n = 1200
        dev_slice = (1200, 1230)
        cache_dir = S2LAB / "additive_cache/tom_bulk_v2"
        wav_npz = cache_dir / "wav_jt_reprice.npz"
        lm_npz = cache_dir / "landmines.npz"
        # Proven Smooth1 winner parameters (`tom_P1_bal`)
        bL, jtb, wJ, jtc, wF, wFree, wLow = 1.85, 1.35, 1.15, 9.2, 1.90, 0.62, 1.25
        dz_mid, dz_it, dz_ie, dz_syl, u_med, u_long = 0.70, 1.00, 0.45, 0.30, 0.50, 0.95
        mw, dw, nw, son_p = 0.24, 0.32, 0.40, 0.20
        add2_forbid_words = {
            "locations", "include", "children", "scattered", "showers",
            "pea", "ay", "em", "emm", "eastern", "central", "mountain", "pacific",
            "alaska", "hawaii", "atlantic", "daylight", "standard", "time",
        }
    else:
        vd_path = S2LAB / "donna/voice"
        voice_dir = ROOT / "en-US/crysmara"
        base_chain = S2LAB / "s215model/donna_v8/chain"
        base_props = S2LAB / "s215model/donna_v8/props"
        base_bundle_p = S2LAB / "s215model/donna_v8_bulk1_cut/golden/bundle.npz"
        orig_keep_p = S2LAB / "s215model/donna_v8_cut/golden/bundle.npz"
        out_dir = S2LAB / "s215model/donna_v8_smooth3"
        out_cut = S2LAB / "s215model/donna_v8_smooth3_cut"
        out_s215 = out_cut / "crysmara.s215"
        clean_dense, clean_fe, clean_tg = S2LAB / "dense/donna_cm_b2_alts", S2LAB / "swife/donna_b", S2LAB / "tgt/donna_b"
        extra_dense, extra_fe = S2LAB / "archive/donna_v8_dense", S2LAB / "archive/donna_v8_fe"
        train_n = 230
        dev_slice = (230, 254)
        cache_dir = S2LAB / "additive_cache/donna_bulk_v2"
        wav_npz = cache_dir / "wav_jt_reprice.npz"
        lm_npz = cache_dir / "landmines.npz"
        # Proven Smooth1 winner parameters (`cm_P2_mid`)
        bL, jtb, wJ, jtc, wF, wFree, wLow = 1.85, 1.25, 0.95, 10.8, 2.05, 0.65, 1.08
        dz_mid, dz_it, dz_ie, dz_syl, u_med, u_long = 0.82, 1.15, 0.48, 0.34, 0.60, 1.10
        mw, dw, nw, son_p = 0.34, 0.48, 0.58, 0.26
        add2_forbid_words = {
            "for", "the", "national", "urgent", "weather", "message",
            "thunderstorm", "thunderstorms", "pittsburgh", "louisburg",
            "cook", "midnight", "tonight", "overnight", "schedule", "putnam",
        }

    for d in {out_dir, out_cut}:
        if d.exists():
            shutil.rmtree(d)
    (out_dir / "chain").mkdir(parents=True)
    (out_dir / "props").mkdir(parents=True)
    (out_dir / "golden").mkdir(parents=True)
    (out_cut / "golden").mkdir(parents=True, exist_ok=True)
    for p in base_props.iterdir():
        if p.is_file():
            shutil.copy2(p, out_dir / "props" / p.name)

    b_base = dict(np.load(base_bundle_p, allow_pickle=True))
    orig_keep = np.load(orig_keep_p, allow_pickle=True)["keep"] if "keep" in np.load(orig_keep_p, allow_pickle=True).files else np.ones(len(b_base["cls"]), dtype=np.uint8)
    labels = [str(s) for s in b_base["labels"]]
    n = len(b_base["cls"])

    w_bt = np.load(wav_npz)
    wav_B = (w_bt["m_e0"], w_bt["m_s0"], w_bt["rms_e"], w_bt["rms_s"])

    # Step A: Pack a temporary clean base `.s215` (with Landmine v2 `keep` mask active!) so `Add2` dumps exact candidate lists!
    d_tmp = expand_and_calibrate_bundle_jt(
        spk, vd_path, b_base, orig_keep, lm_npz, wav_npz, wav_B,
        clean_dense, clean_fe, train_n, extra_dense, extra_fe, set(),
        mw, dw, nw, son_p,
    )
    np.savez(out_cut / "golden/bundle.npz", **d_tmp)
    tmp_base_s215 = out_cut / "_tmp_base.s215"
    subprocess.run([str(PY), "s215_pack.py", "model", str(out_cut / "golden"), str(base_chain), str(out_dir / "props"), str(tmp_base_s215)],
                   cwd=str(ROOT / "reveng/s215"), stdout=subprocess.DEVNULL, check=True)

    # Step B: Compile targeted `Add2` trees (`0` stale Add1 conflicts, explicit `eos` vs `mid` prosodic bounds!)
    F_anc = clean_z(np.load(cache_dir / "F_anc_v2.npy"))
    # First ~150k rows of F_anc_v2.npy are general prose + foil sentences (`guard_v2_*`)
    F_anc_prose = F_anc[:180000]
    add2_stay, add2_unit, add2_entry, explicit_pairs, add2_pos_rows = compile_targeted_add2_trees(
        spk, voice_dir, tmp_base_s215, cache_dir, F_anc_prose
    )
    tmp_base_s215.unlink(missing_ok=True)

    # Step C: Compile `Bulk2` MTCUF trees from cached `verified_stretch_rows_v2.pkl` (excluding quarantined units & Add2 words/rows!)
    keep_final = d_tmp["keep"]
    raw_bulk_rows = pickle.loads((cache_dir / "verified_stretch_rows_v2.pkl").read_bytes())
    filtered_bulk = {}
    for (rkey, uid), val in raw_bulk_rows.items():
        if not keep_final[int(uid)]:
            continue
        # rkey format in Bulk1: `bulk:{kind}:{'_'.join(w_tup)}:{span_role}:...`
        parts = rkey.split(":")
        w_tokens = parts[2].split("_") if len(parts) > 2 else []
        if any(wt in add2_forbid_words for wt in w_tokens):
            continue
        filtered_bulk[(rkey, int(uid))] = val
    F_anc_bulk = clean_z(np.vstack([F_anc, add2_pos_rows])) if len(add2_pos_rows) else F_anc
    bulk_stay, bulk_unit, bulk_entry = compile_verified_kd_trees(F_anc_bulk, filtered_bulk, u_wt=18.0, e_wt=12.0, s_wt=-7.0)

    # Also protect all cross-recording pairs inside Bulk2's kept sequences? Explicit Add2 pairs + MTCUF un-pruning already cover them!
    d_ship = expand_and_calibrate_bundle_jt(
        spk, vd_path, b_base, orig_keep, lm_npz, wav_npz, wav_B,
        clean_dense, clean_fe, train_n, extra_dense, extra_fe, explicit_pairs,
        mw, dw, nw, son_p,
    )

    # Step D: Cohesion + Run-Span trees (`Smooth2`)
    coh_stay = build_cohesion_stay_trees(labels, dz_mid, dz_it, dz_ie, dz_syl)
    run_unit = build_run_span_unit_trees(labels, u_med, u_long)

    append_trees_to_model_txt(base_chain / "stay.txt", out_dir / "chain/stay.txt", add2_stay + bulk_stay + coh_stay)
    append_trees_to_model_txt(base_chain / "unit.txt", out_dir / "chain/unit.txt", add2_unit + bulk_unit + run_unit)
    append_trees_to_model_txt(base_chain / "entry.txt", out_dir / "chain/entry.txt", add2_entry + bulk_entry)
    append_trees_to_model_txt(base_chain / "pair.txt", out_dir / "chain/pair.txt", add2_entry + bulk_entry)

    w_dict = json.loads(str(b_base["weights"]))
    w_dict.update({"bL": bL, "jtb": jtb, "wJ": wJ, "jtc": jtc, "wF": wF, "wFree": wFree, "wLow": wLow})
    w_json = json.dumps(w_dict, sort_keys=True)

    # Step E: Export 3 golden clips & verify 0-ULP C engine parity (`spfy_s215_check`)!
    print(f"  [{spk}] Running 0-ULP C parity check (spfy_s215_check)...", flush=True)
    if spk == "tom":
        cmd = (
            f"source tom_env.sh && "
            f"export S215_FE={S2LAB}/swife/tom S215_TG={S2LAB}/tgt/tom S215_CLIPS=/mnt/d/__crs/wayback_by_speaker/tom "
            f"S215_SPLIT=1200,1230,1335 MTCUF_DATA={S2LAB}/restore_c2/voice/all/mtcuf_data "
            f"S215_VD={S2LAB}/restore_c2/voice/all S215_DENSE={S2LAB}/dense/tom_restored_c21_alts "
            f"S215_ACOUSTIC={S2LAB}/restore_c2/voice/all/acoustic.npy && "
            f"{PY} tom_chain.py --train 1200 --dev 30 --test 25 --eval-at 1200 --k 300 --lists --targets $S215_TG "
            f"--negs all --max-negs 56 --entry lambdarank --join-net {S2LAB}/s215model/restored_c6/jc_net.npz "
            f"--jt --contour-v3 --cohesive-v4 --f0-gain 1.32 --curve --unit --pair --m-unlisted 20 --p-unlisted 24 "
            f"--target-term --fast --pair-keep 8 --procs 22 --weak-joins 0.0 --breaks --no-diag --no-stock "
            f"--props {out_dir}/props --extra {S2LAB}/archive/restored_c3_fe,{S2LAB}/archive/restored_c3_dense,{S2LAB}/archive/restored_c3_tgt,1.0 "
            f"--extra-skip stay --per-clip 120 --extra-unit-cap 16 "
            f"--load {out_dir}/chain --golden {out_dir}/golden --golden-clips 3 --golden-weights '{w_json}'"
        )
    else:
        cmd = (
            f"source tom_env.sh && source donna_env.sh && "
            f"export S215_FE={S2LAB}/swife/donna_b S215_TG={S2LAB}/tgt/donna_b S215_CP={S2LAB}/clip_pitch/donna_b "
            f"S215_CLIPS={S2LAB}/donna/clips_b MTCUF_DATA={S2LAB}/donna/voice/mtcuf_data S215_VD={S2LAB}/donna/voice "
            f"S215_DENSE={S2LAB}/dense/donna_cm_b2_alts S215_ACOUSTIC={S2LAB}/donna/voice/acoustic.npy && "
            f"{PY} tom_chain.py --train 230 --dev 24 --test 50 --eval-at 230 --k 300 --lists --targets $S215_TG "
            f"--negs all --max-negs 56 --entry lambdarank --join-net {S2LAB}/s215model/donna_v8/jc_net.npz "
            f"--jt --reprice-flat-jt --contour-v3 --f0-gain 1.85 --curve --unit --pair --m-unlisted 20 --p-unlisted 24 "
            f"--target-term --fast --pair-keep 8 --procs 22 --weak-joins 0.0 --breaks --no-diag --no-stock "
            f"--props {out_dir}/props --extra {S2LAB}/archive/donna_v8_fe,{S2LAB}/archive/donna_v8_dense,{S2LAB}/archive/donna_v8_tgt,1.0 "
            f"--extra-skip stay --per-clip 160 --extra-unit-cap 16 "
            f"--load {out_dir}/chain --golden {out_dir}/golden --golden-clips 3 --golden-weights '{w_json}'"
        )

    subprocess.run(["bash", "-lc", cmd], cwd=str(ROOT / "reveng/s215"), check=True, stdout=open(out_dir / "5_golden.log", "w"), stderr=subprocess.STDOUT)
    subprocess.run([str(PY), "s215_pack.py", "model", str(out_dir / "golden"), str(out_dir / "chain"), str(out_dir / "props"), str(out_dir / "parity.s215")],
                   cwd=str(ROOT / "reveng/s215"), stdout=subprocess.DEVNULL, check=True)
    subprocess.run([str(PY), "s215_pack.py", "gold", str(out_dir / "golden")], cwd=str(ROOT / "reveng/s215"), stdout=subprocess.DEVNULL, check=True)
    golds = sorted((out_dir / "golden").glob("*.gold"))
    chk = subprocess.run([str(CHECK), str(out_dir / "parity.s215"), "--fe", str(clean_fe), *[str(g) for g in golds]],
                         capture_output=True, text=True, check=True)
    (out_dir / "parity.s215").unlink(missing_ok=True)
    print("\n".join("  [0-ULP Check] " + ln for ln in chk.stdout.splitlines()[-4:]), flush=True)

    # Step F: Pack shipping `.s215` with upgraded `d_ship` bundle!
    d_ship["v2_flags"] = np.int64(15)
    d_ship["weights"] = np.array(w_json)
    np.savez(out_cut / "golden/bundle.npz", **d_ship)
    subprocess.run([str(PY), "s215_pack.py", "model", str(out_cut / "golden"), str(out_dir / "chain"), str(out_dir / "props"), str(out_s215)],
                   cwd=str(ROOT / "reveng/s215"), check=True)

    # Evaluate DEV metrics
    vo = Voice(vd_path)
    labels_v, _ = load_vin(next(vd_path.glob("*.vin")))
    bad_fa = bad_fa_mask(vo, labels_v, d_ship["cls"])
    cont = d_ship["cont"].astype(bool)
    valid_u = (~bad_fa) & (d_ship["keep"] != 0)
    rng = np.random.default_rng(1)
    all_s = sorted(p.stem for p in clean_dense.glob("*.json") if (clean_fe / f"{p.stem}.fe").exists())
    shuf = rng.permutation(all_s).tolist()
    dev_stems = [s for s in shuf[dev_slice[0]:dev_slice[1]] if (clean_tg / f"{s}.npy").exists()]
    m = eval_dev_smoothness_and_acc(spk, vo, cont, valid_u, wav_B, clean_dense, clean_fe, clean_tg, dev_stems, out_s215)
    print(f"  [{spk} DEV] HP={m[0]:5.2f}% | WW={m[1]:5.2f}% | Cuts={m[2]:5.2f}% "
          f"(midPh={m[3]:4.2f}%, inWord={m[4]:5.2f}%, wordBnd={m[5]:4.2f}%) | "
          f"run={m[6]:.2f}hp | melMed={m[7]:.3f} p90={m[8]:.3f} | dBp90={m[9]:.2f}dB", flush=True)


if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "both"
    if which in ("tom", "both"):
        build_smooth2_voice("tom")
    if which in ("donna", "both"):
        build_smooth2_voice("donna")
