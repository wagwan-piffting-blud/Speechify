"""Smooth5 + Generalized MTCUF Un-Pruning, Settled Rulebook Trees, & 3-Broadcast Reconciliation
(`s215_smooth5_mtcuf.py`).

Layers built natively into `tomnoaa.s215` and `crysmara.s215` (zero runtime `.s2m` pin tables, zero C edits):
  1. Corpus-Wide `list_units` + `jt_left` Un-Pruning:
     - Restores every valid kept non-landmine unit `u` attested in 2.1.5 MTCUF training/archive traces
       (strictly excluding held-out `TEST`!) and settled MTCUF rulebooks into `list_units` for `(l, c, r)`.
     - Un-prunes acoustically clean (`dj <= 5.5 dB, mj <= mel_p75`, `wt >= 1`) 2.1.5 MTCUF joins + all
       explicit rulebook/MTCUF cross-recording pairs into `jt_left / jt_cost`.
  2. Generalized Settled Rulebook K-D Trees (`.s2m` -> native GBDT K-D boxes):
     - Compiles all non-conflicting ear/MTCUF-settled context rules from `en-US/tom/tom.s2m` (mapped via
       `uid_map.npy`) and `en-US/crysmara/crysmara.s2m` over diverse short/long carrier sentences with
       wide clause-length bounds (`col 69`, `col 82`) and 0 general-English prose leaks.
  3. Smoothness-Gated MTCUF Upgrades (`Add2` + `Bulk3`):
     - Preserves 100% of user-approved Smooth3/Smooth4 rules (Tom colon timezones with falling EOS `Time.`
       and rising pre-comma `Time,`, `scattered showers`, `locations/include`, `children`; CrysMara restored
       `vpq1_060.0` `for...?`, `Cook`, `Pittsburgh`, `midnight`, `tonight`, `overnight`, `schedule`, `Putnam`).
     - Adds pre-vowel flapped `tonight` (`t ax n ay dx`), unbroken `AM Eastern` (`165006..165019`),
       `has issued`, `cities of`, `until`, `during`, `interior`, `use`, `South Dakota`, `Sioux Falls`,
       `areas`, `advised`, `park`, `Wisconsin` (all positions), `you are stranded`, `be ... to reach`,
       `Run your`, plus expanded `Bulk3` corpus consensus (`count >= 4, det >= 0.75`).
"""
import hashlib
import json
import os
import pickle
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

sys.path.insert(0, "/home/wags/Documents/Speechify/reveng/s215")
sys.path.insert(0, "/home/wags/Documents/Speechify/reveng/spfy4/tools/voicebuild")

from ccos_cmp import load as load_vin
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
from s215_smooth_cohesion import build_cohesion_stay_trees, build_run_span_unit_trees
from s215_waveform_jt import SONORANT_NAMES, load_mtcuf_units_and_wave
from vote_alts_pass import bad_fa_mask


def build_plural_bleed_stop_guard(d: dict, labels: list[str], spk: str = "tom", vd_path: Path | None = None):
    """Generalized fix for singular words sounding plural due to pre-sibilant coarticulation / WSOLA lookahead bleed:
      1) Pre-pause stop guard (`col 75 < 0.5`): penalizes pre-sibilant R-stops (`t2,d2,k2,p2`, `ctx[2] in {'s','z'}`)
         right before `pau` (0.00% usage in 2.1.5 Tom Gold), leaving true plurals (`col 75 >= 1.0`) 100% untouched.
      2) On CrysMara (`donna`), also guards all R-half non-fricative units whose `.vdb` WSOLA crossfade lookahead window
         (`-4ms..+18ms` across the right boundary into `u+1`) physically contains high-frequency sibilant frication
         (e.g. `77915` `n2` from `'Johnson [said]'`, `zcr=0.66, hf=0.821`, which made `'Wisconsin Emergency'` sound like
         `'Wisconsins Emergency'`, used <0.1% in 2.1.5 Donna Gold) whenever the target next phone is NOT that sibilant
         (`col 6 < 0.5` and `col 2 > 0.45`). True plurals & sibilant-followed words (`col 6 == 1.0`) remain untouched!"""
    cls = d["cls"]
    keep = d["keep"]
    ctx = d["ctx"]
    U = clean_z(d["U"])
    stops = {labels.index(ph) for ph in ("t", "d", "k", "p") if ph in labels}
    sibs = {labels.index(ph) for ph in ("s", "z") if ph in labels}

    u_boxes, s_boxes = [], []
    for u in range(len(cls)):
        if not keep[u] or (int(cls[u]) & 1) != 1 or (int(cls[u]) >> 1) not in stops:
            continue
        if int(ctx[u, 2]) not in sibs:
            continue
        c_val = float(cls[u])
        bounds = [(43, c_val - 0.25, c_val + 0.25), (75, -0.5, 0.5)]
        for uf in UNIT_COLS:
            v = float(U[u, uf - 14])
            bounds.append((uf, v - 1e-4, v + 1e-4))
        # Note: in S2 C runtime, `uc = -eval(unit_model)` (+ is reward, - is penalty!) and `z = eval(stay_model)` (+ is penalty)!
        u_boxes.append((bounds, -22.0))
        s_boxes.append((bounds, +10.0))

    n_wsola = 0
    if spk == "donna" and vd_path is not None:
        fric_or_pau = {labels.index(ph) for ph in ("s", "z", "sh", "zh", "ch", "jh", "th", "f", "hh", "pau") if ph in labels}
        sib_all = {labels.index(ph) for ph in ("s", "z", "sh", "zh", "ch", "jh") if ph in labels}
        x_w, st_w, du_w = load_mtcuf_units_and_wave(vd_path, len(cls))
        for u in range(len(cls) - 1):
            if not keep[u] or (int(cls[u]) & 1) != 1 or (int(cls[u]) >> 1) in fric_or_pau:
                continue
            if int(ctx[u, 2]) not in sib_all:
                continue
            e_u = int(st_w[u] + du_w[u])
            if e_u < 64 or e_u + 144 > len(x_w):
                continue
            win = x_w[e_u - 32 : e_u + 144].astype(np.float64)
            zcr = float(np.mean(np.abs(np.diff(np.signbit(win)))))
            spec = np.abs(np.fft.rfft(win * np.hanning(len(win)))) ** 2
            freqs = np.fft.rfftfreq(len(win), 1.0 / 8000.0)
            hf = float(spec[freqs >= 2400].sum() / (spec[freqs >= 140].sum() + 1e-12))
            rms = float(20.0 * np.log10(np.sqrt(np.mean(win ** 2)) + 1e-12))
            if hf >= 0.18 and zcr >= 0.18 and rms >= -46.0:
                c_val = float(cls[u])
                b_w = [(43, c_val - 0.25, c_val + 0.25), (6, -0.5, 0.5), (2, 0.45, 999.0)]
                for uf in UNIT_COLS:
                    v = float(U[u, uf - 14])
                    b_w.append((uf, v - 1e-4, v + 1e-4))
                u_boxes.append((b_w, -20.0))
                s_boxes.append((b_w, +9.0))
                n_wsola += 1

    u_trees = compile_boxes_to_packed_trees(u_boxes)
    s_trees = compile_boxes_to_packed_trees(s_boxes)
    print(f"  [plural-bleed guard] Compiled {len(u_boxes)} guards ({n_wsola} WSOLA lookahead bleed) into {len(u_trees)}/{len(s_trees)} trees!", flush=True)
    return s_trees, u_trees


def parse_nonconflicting_s2m_rules(spk: str, keep_arr: np.ndarray, cont_arr: np.ndarray, cls_arr: np.ndarray,
                                   labels: list[str], sacred_words: set[str]):
    """Load ONLY empirically verified `.s2m` rules that achieve >=75% exact match on 2.1.5 TRAIN
    broadcasts and/or positive Fisher-z waveform coherence wins with 0 losses!"""
    s2m_p = ROOT / ("en-US/tom/tom.s2m" if spk == "tom" else "en-US/crysmara/crysmara.s2m")
    um_tom = np.load(S2LAB / "restore_c2/voice/all/uid_map.npy") if spk == "tom" else None

    if spk == "tom":
        verified_allow = {
            "service", "includes", "capable", "windows",
            "blankets", "melbourne", "body", "lady", "basements", "sanitary", "plant",
            "toilets", "residents", "emergency",
        }
        verified_ctx = {("in", "service", "*"), ("at", "northeast", "*"), ("will", "*", "be"), ("be", "will", "*")}
    else:
        verified_allow = {"sullivan", "able"}
        verified_ctx = {("you", "if", "become"), ("you", "*", "become")}

    raw = []
    seen = set()
    for ln in s2m_p.read_text(encoding="utf-8").splitlines():
        ln = ln.split("#", 1)[0].strip()
        if not ln:
            continue
        parts = ln.split()
        w, pv, nx = parts[0].lower(), parts[1].lower(), parts[2].lower()
        if w in sacred_words or len(parts[3:]) < 4 or (len(parts[3:]) % 2 != 0):
            continue
        if w not in verified_allow and (w, pv, nx) not in verified_ctx:
            continue
        uids = tuple(int(um_tom[int(x)]) if um_tom is not None else int(x) for x in parts[3:])
        if any(u < 0 or u >= len(keep_arr) or not keep_arr[u] for u in uids):
            continue
        n_ph_w = len(uids) // 2
        bad_mid_son = False
        for pi_w in range(n_ph_w):
            u0, u1 = uids[2 * pi_w], uids[2 * pi_w + 1]
            if labels[int(cls_arr[u0]) >> 1] in SONORANT_NAMES and not (u1 == u0 + 1 and bool(cont_arr[u1])):
                bad_mid_son = True
                break
        if bad_mid_son:
            continue
        cuts = sum(1 for k in range(1, len(uids)) if not (uids[k] == uids[k - 1] + 1 and bool(cont_arr[uids[k]])))
        if cuts > max(1, n_ph_w // 2):
            continue
        if (w, pv, nx) in seen:
            continue
        seen.add((w, pv, nx))
        raw.append((w, pv, nx, uids))
    return raw


def expand_and_calibrate_bundle_jt(
    spk: str,
    vd_path: Path,
    base_bundle: dict,
    orig_keep: np.ndarray,
    landmine_npz: Path,
    wav_npz: Path,
    wav_B: tuple,
    clean_dense: Path,
    clean_fe: Path,
    train_n: int,
    extra_dense: Path,
    extra_fe: Path,
    explicit_good_pairs: set,
    extra_list_triples: list[tuple[int, int, int, int]],
    mel_wt: float,
    db_wt: float,
    ncc_wt: float,
    son_pen: float,
) -> dict:
    """Apply Landmine v2 `keep` + `carrier`, restore CrysMara `vpq1_060.0` `324182..324187`,
    un-prune `list_units` for attested 2.1.5 triphone picks, and un-prune `jt_left / jt_cost`."""
    t0 = time.perf_counter()
    d = {k: (v.copy() if hasattr(v, "copy") else v) for k, v in base_bundle.items()}
    lm = np.load(landmine_npz)
    keep_new = (orig_keep.astype(np.uint8) & lm["keep"].astype(np.uint8)).copy()
    if spk == "donna":
        for u in list(range(91886, 91892)) + list(range(141346, 141352)) + [252270, 252271, 61926, 61927, 61944, 61945, 61946, 61947]:
            keep_new[u] = 0
        assert int((keep_new & (~orig_keep.astype(np.uint8))).sum()) == 0
        keep_new[324182:324188] = 1
        d["cls"][324182:324188] = [34, 35, 6, 7, 66, 67]
        d["cont"][324182:324188] = True
        d["file_idx"][324182:324188] = 6132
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

    # 1) Same-recording studio split re-linking (exact match to Smooth2/3/4!)
    studio_relink_pairs = set()
    vo = Voice(vd_path)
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

    # 2) Gather attested 2.1.5 MTCUF training joins AND missing `list_units` triphones (strictly train/archive only!)
    labels_v, _ = load_vin(next(vd_path.glob("*.vin")))
    bad_fa = bad_fa_mask(vo, labels_v, cls)
    valid_u = (~bad_fa) & (keep_new != 0)

    rng = np.random.default_rng(1)
    all_clean = sorted(p.stem for p in clean_dense.glob("*.json") if (clean_fe / f"{p.stem}.fe").exists())
    shuf_clean = rng.permutation(all_clean).tolist()
    train_stems = shuf_clean[:train_n]
    heldout = set(shuf_clean[train_n:])

    lid_map = {nm: i for i, nm in enumerate(labels)}
    l2f = d["l2f"]
    list_add_by_key = defaultdict(set)  # key -> {uid, ...}

    def record_list_triphones(phrases, g):
        for buf in phrases:
            # Build flat phone list of this phrase stretch
            ph_seq = []
            for _, phs, _ in buf:
                ph_seq.extend(phs)
            s_base = 2 * buf[0][2]
            n_p = len(ph_seq)
            for pi_i in range(n_p):
                c_id = lid_map.get(ph_seq[pi_i], -1)
                l_id = lid_map.get(ph_seq[pi_i - 1], pau_id) if pi_i > 0 else pau_id
                r_id = lid_map.get(ph_seq[pi_i + 1], pau_id) if pi_i + 1 < n_p else pau_id
                if c_id < 0 or l_id < 0 or r_id < 0:
                    continue
                af, bf, rf = int(l2f[l_id]), int(l2f[c_id]), int(l2f[r_id])
                if af < 0 or bf < 0 or rf < 0:
                    continue
                for h in (0, 1):
                    sl_idx = s_base + 2 * pi_i + h
                    gu = int(g[sl_idx])
                    if gu >= 0 and valid_u[gu] and int(cls[gu]) == (c_id * 2 + h):
                        k_tri = (af * 2 + h) * 10000 + (bf * 2 + h) * 100 + (rf * 2 + h)
                        list_add_by_key[k_tri].add(gu)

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
                        mtcuf_pair_counts[(lu, ru)] += 2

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

    for l_id, c_cls, r_id, uid_add in extra_list_triples:
        h = c_cls & 1
        af, bf, rf = int(l2f[l_id]), int(l2f[c_cls >> 1]), int(l2f[r_id])
        if af >= 0 and bf >= 0 and rf >= 0 and keep_new[uid_add] and int(cls[uid_add]) == c_cls:
            k_tri = (af * 2 + h) * 10000 + (bf * 2 + h) * 100 + (rf * 2 + h)
            list_add_by_key[k_tri].add(int(uid_add))

    w_cache = np.load(wav_npz)
    l_mel = w_cache["l_mel"]
    l_db = w_cache["l_db"]
    l_ncc = w_cache["l_ncc"]
    mel_p45 = float(np.percentile(l_mel, 45))
    mel_p75 = float(np.percentile(l_mel, 75))
    mel_p80 = float(np.percentile(l_mel, 80))
    mel_iqr = float(np.percentile(l_mel, 75) - np.percentile(l_mel, 25) + 1e-6)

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
    burst_surch = np.where(pre_pau_burst[old_left] & ((cls[jt_ru] >> 1) != pau_id), 3.80, 0.0)

    cal_cost = np.maximum(0.20, old_cost + mel_wt * ex_mel + db_wt * ex_db + ncc_wt * ex_ncc + son_surch + trans_bonus + burst_surch).astype(np.float32)

    # Generalized MTCUF join un-pruning: `wt >= 2` (`dj <= 6.8, mj <= mel_p80`) AND `wt == 1` if super-clean (`dj <= 5.2, mj <= mel_p75`)!
    cand_mtcuf_pairs = list(mtcuf_pair_counts.keys())
    extra_by_r = defaultdict(dict)
    for lu, ru in studio_relink_pairs:
        extra_by_r[ru][lu] = 0.02

    if cand_mtcuf_pairs:
        lu_arr = np.array([p[0] for p in cand_mtcuf_pairs], dtype=np.int32)
        ru_arr = np.array([p[1] for p in cand_mtcuf_pairs], dtype=np.int32)
        wts_arr = np.array([mtcuf_pair_counts[p] for p in cand_mtcuf_pairs], dtype=np.int32)
        le = m_e0[lu_arr] - m_e0[lu_arr].mean(axis=1, keepdims=True)
        rs = m_s0[ru_arr] - m_s0[ru_arr].mean(axis=1, keepdims=True)
        mj = np.sqrt(((le - rs) ** 2).mean(axis=1))
        dj = np.abs(rms_e[lu_arr] - rms_s[ru_arr])
        min_wt = 3 if spk == "tom" else 2
        for idx_p, (lu, ru) in enumerate(cand_mtcuf_pairs):
            wt_p = int(wts_arr[idx_p])
            if wt_p >= min_wt and dj[idx_p] <= 6.8 and mj[idx_p] <= mel_p80:
                c_est = float(0.28 + 0.22 * max(0.0, (mj[idx_p] - mel_p45) / mel_iqr) + 0.18 * max(0.0, dj[idx_p] - 3.5) / 3.5)
                if lu not in extra_by_r[ru] or c_est < extra_by_r[ru][lu]:
                    extra_by_r[ru][lu] = c_est

    for lu, ru in explicit_good_pairs:
        if 0 <= lu < n and 0 <= ru < n and keep_new[lu] and keep_new[ru] and not (ru == lu + 1 and cont[ru]):
            extra_by_r[ru][lu] = min(extra_by_r[ru].get(lu, 0.16), 0.16)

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
                    row_map[lu_i] = 0.16 if (lu_i, r) in explicit_good_pairs else float(c_i)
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

        for k_off, u_dst in enumerate(range(324182, 324186)):
            d["U"][u_dst, 6] = float(24 + k_off)
            d["U"][u_dst, 7] = float(5 - k_off)
            d["U"][u_dst, 8] = 30.0

        b_f = int(l2f[labels.index("f")])
        r_ao = int(l2f[labels.index("ao")])
        for prev_nm in ("ng", "ch", "iy", "t", "s", "z", "d", "er", "n", "l"):
            if prev_nm in labels:
                a_p = int(l2f[labels.index(prev_nm)])
                if a_p >= 0:
                    list_add_by_key[(a_p * 2) * 10000 + (b_f * 2) * 100 + (r_ao * 2)].add(324182)

    # Un-prune `list_units` across all attested 2.1.5 triphone keys!
    lk = d["list_keys"]
    lp_arr = d["list_ptr"]
    lu_old = d["list_units"]
    new_lu_parts = []
    new_lp = np.zeros_like(lp_arr)
    cur_lu = 0
    added_list_u = 0
    for i_l in range(len(lk)):
        k_val = int(lk[i_l])
        sl = lu_old[lp_arr[i_l]:lp_arr[i_l + 1]]
        adds = list_add_by_key.get(k_val)
        if adds:
            existing = set(sl.tolist())
            to_add = sorted(u for u in adds if u not in existing and keep_new[u])
            if to_add:
                sl = np.append(sl, np.array(to_add, dtype=sl.dtype))
                added_list_u += len(to_add)
        new_lu_parts.append(sl)
        cur_lu += len(sl)
        new_lp[i_l + 1] = cur_lu
    d["list_ptr"] = new_lp
    d["list_units"] = np.concatenate(new_lu_parts)

    print(f"  [{spk}] Bundle upgraded in {time.perf_counter()-t0:.1f}s: kept={int(d['keep'].sum()):,}, "
          f"+{added_list_u:,} candidate-list units restored, +{added_studio} studio splits, "
          f"+{added_mtcuf:,} MTCUF 2.1.5 joins -> {cur:,} total edges!", flush=True)
    return d


def compile_targeted_and_s2m_trees(
    spk: str,
    voice_dir: Path,
    base_s215: Path,
    cache_dir: Path,
    F_anc_base: np.ndarray,
    s2m_rules: list[tuple[str, str, str, tuple[int, ...]]],
    cont_arr: np.ndarray,
    cls_arr: np.ndarray,
    labels: list[str],
):
    """Compile all Sacred Add2 rules + Generalized `.s2m` Rulebook rules + Smoothness-Gated 3-Example MTCUF rules!"""
    cache_dir.mkdir(parents=True, exist_ok=True)
    spec_cache = cache_dir / "smooth5_specs_fe_tg"
    spec_cache.mkdir(parents=True, exist_ok=True)

    rule_rows = {}       # (rkey, uid) -> ([F_row, ...], want_stay, extra_bounds_list)
    extra_neg_rows = []
    explicit_pairs = set()
    extra_list_triples = []  # (l_id, c_cls, r_id, uid)

    def add_seq_pairs(seq):
        for k in range(1, len(seq)):
            if not (seq[k] == seq[k - 1] + 1 and cont_arr[seq[k]]):
                explicit_pairs.add((int(seq[k - 1]), int(seq[k])))

    # Add cross-rec pairs inside all s2m rules too!
    for _, _, _, uids in s2m_rules:
        add_seq_pairs(uids)

    if spk == "tom":
        # Sacred Smooth4 sequences
        loc_seq = [160107, 160108, 93330, 93331, 93332, 93333, 115462, 115463, 115464, 115465,
                   161321, 161322, 161323, 161324, 161325, 161326]
        inc_seq = [48354, 48355, 48356, 48357, 48358, 48359, 135119, 135120, 135121, 135122, 70664, 70665]
        chi_seq = list(range(103719, 103733))
        scat_seq = list(range(162032, 162044))
        show_seq = [162003, 162004, 161947, 161948, 161949, 153508, 153509, 23791]

        am_east_seq = [165006, 165007, 165008, 165009]  # Unbroken studio `AM Eastern` (`165006..165019`)!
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

        # Smoothness-verified MTCUF sequences from `NWS_Warning` & `Sioux`
        for_pau_seq = [159901, 159902, 122175, 122176, 122177, 122178]  # Tom `warning for...` (`ef_fohr_20261014_042553`)!
        has_iss_has = [164963, 164964, 29649, 29650, 164967, 164968]
        has_iss_iss = [164969, 164970, 164971, 164972, 164878, 164879, 164880, 164881]
        cities_seq = [60159, 60160, 60161, 60162, 60163, 60164, 60165, 169536, 169537, 169538]  # Unbroken `s ih dx iy_0` (`0` cuts -> clean "the cities of"!)
        cities_of_seq = [78437, 78438, 99281, 99282]
        paisley_seq = [152083, 152084, 152085, 136774, 136775, 136776, 85768, 85769, 85770, 85771]  # Clean MLB 2.1.5 "Paisley"!
        indic_seq = [169661, 169662, 169663, 27512, 27513, 27514, 27515, 27516, 27517, 27518, 27519, 27520,
                     60141, 60142, 60143, 60144, 60145, 60146]  # Exact 2-cut MLB 2.1.5 "indicated"!
        until_bos_seq = [47858, 47859, 47860, 47861, 113060, 113061, 113062, 113063]
        forty_mid_seq = [27613, 27614, 162993, 162994, 162995, 162996, 162997, 162998, 162999, 163000]
        twenty_mid_seq = list(range(7698, 7710))
        during_seq = [159706, 159707, 90910, 90911, 90912, 23093, 23094, 23095, 23096, 23097]
        use_bos_seq = [169561, 169562, 112572, 112573, 112574, 127509]
        areas_eos_seq = [153633, 153634, 167950, 167951, 167952, 71603, 71604, 71605, 71606, 71607]
        area_eos_seq = [111285, 131673, 131674, 156880, 156881, 156882, 156883, 156884]
        western_seq = [30343, 30344, 30345, 30346, 30347, 30348, 30349, 168497, 168498, 168499, 168500, 168501]
        avenue_mid_seq = [8575, 8576, 8577, 8578, 2455, 2456, 2457, 2458, 2459, 2460]  # 1-cut clean "Avenue" (fixes "having new"!)
        advised_seq = [72573, 72574, 72575, 72576, 72577, 72578, 72579, 72580, 128135, 128136, 128137, 128138]
        dakota_seq = [145243, 145244, 92889, 92890, 92891, 92892, 92893, 92894, 92895, 92896, 83863, 83864]
        falls_seq = [145580, 145581, 145582, 145583, 145584, 145585, 145586, 145587]

        for sq in (loc_seq, inc_seq, chi_seq, scat_seq + show_seq, am_east_seq + east_seq, am_em_seq,
                   pm_pea_seq + pm_em_seq, east_seq, cent_seq, mtn_seq, pac_seq, day_seq, std_eos_seq, std_mid_seq,
                   day_seq + time_eos_day_seq, std_eos_seq + time_eos_std_seq,
                   day_seq + time_comma_mid_seq, day_seq + time_inphr_mid_seq,
                   std_mid_seq + time_comma_mid_seq, std_mid_seq + time_inphr_mid_seq,
                   for_pau_seq, has_iss_has + has_iss_iss, cities_seq + cities_of_seq, paisley_seq, indic_seq,
                   until_bos_seq, forty_mid_seq, twenty_mid_seq, during_seq, use_bos_seq, areas_eos_seq, area_eos_seq,
                   western_seq, avenue_mid_seq, advised_seq, dakota_seq, falls_seq):
            add_seq_pairs(sq)

        ZONES = {"eastern", "central", "mountain", "pacific", "alaska", "hawaii", "atlantic"}
        DST = {"daylight", "standard"}

        def res_tom(words, F_slots):
            rules = {}
            nw = len(words)
            # Determine phrase breaks (`c68 == 0` or `c82 == 0` -> phrase-final `$`)
            for wi, (w, ph, s0) in enumerate(words):
                if s0 >= len(F_slots) or F_slots[s0] is None:
                    continue
                r0 = F_slots[s0][1][0]
                is_phr_start = (float(r0[78]) <= 0.5)
                is_phr_end = (float(r0[77]) <= 0.5)
                prev_w = "^" if is_phr_start else words[wi - 1][0]
                next_w = "$" if is_phr_end else words[wi + 1][0]
                raw_prev = words[wi - 1][0] if wi > 0 else "^"
                raw_next = words[wi + 1][0] if wi + 1 < nw else "$"
                eb_any_len = [(68, -0.5, 1.5), (69, -0.5, 999.0), (80, -0.5, 999.0), (82, -0.5, 999.0)]

                # 1) Sacred Smooth4 rules (highest priority!)
                if wi == 0 and w == "locations" and len(ph) == 8:
                    for k in range(16):
                        rules[s0 + k] = (f"loc:{k:02d}", loc_seq[k], k > 0 and loc_seq[k] == loc_seq[k - 1] + 1, eb_any_len)
                    continue
                if w == "include" and len(ph) == 6 and raw_prev in ("impacted", "warning", "path"):
                    for k in range(12):
                        rules[s0 + k] = (f"inc:{k:02d}", inc_seq[k], k > 0 and inc_seq[k] == inc_seq[k - 1] + 1, [(69, -0.5, 999.0)])
                    continue
                if w == "children" and len(ph) == 7:
                    for k in range(14):
                        rules[s0 + k] = (f"chi:{k:02d}", chi_seq[k], k > 0, [(69, -0.5, 999.0)])
                    continue
                if w == "scattered" and len(ph) == 6 and raw_next == "showers":
                    for k in range(12):
                        rules[s0 + k] = (f"scat:{k:02d}", scat_seq[k], k > 0, eb_any_len)
                    continue
                if w == "showers" and len(ph) == 4 and raw_prev == "scattered":
                    for k in range(8):
                        rules[s0 + k] = (f"show:{k:02d}", show_seq[k], k > 0 and show_seq[k] == show_seq[k - 1] + 1, [(69, -0.5, 999.0)])
                    continue
                if w == "pea" and ph == ["p", "iy"] and raw_next == "em" and wi + 2 < nw and words[wi + 2][0] in ZONES:
                    for k in range(4):
                        rules[s0 + k] = (f"pm_p:{k:02d}", pm_pea_seq[k], k > 0, eb_any_len)
                    continue
                if w == "em" and ph == ["eh", "m"] and raw_prev == "pea" and raw_next in ZONES:
                    for k in range(4):
                        rules[s0 + k] = (f"pm_m:{k:02d}", pm_em_seq[k], k > 0, eb_any_len)
                    continue
                if w in ("em", "emm") and ph == ["eh", "m"] and raw_prev == "ay" and raw_next in ZONES:
                    use_am = am_east_seq if raw_next == "eastern" else am_em_seq
                    tag_am = "east" if raw_next == "eastern" else "oth"
                    for k in range(4):
                        rules[s0 + k] = (f"am_m_{tag_am}:{k:02d}", use_am[k], k > 0, eb_any_len)
                    continue
                if w == "eastern" and len(ph) == 5 and raw_next in DST:
                    w_st0 = (raw_prev in ("em", "emm"))  # 165009 -> 165010 is same-recording contiguous!
                    for k in range(10):
                        rules[s0 + k] = (f"tz_east:{k:02d}", east_seq[k], (w_st0 if k == 0 else True), eb_any_len)
                    continue
                if w == "central" and len(ph) == 6 and raw_next in DST:
                    for k in range(12):
                        rules[s0 + k] = (f"tz_cent:{k:02d}", cent_seq[k], k > 0 and cent_seq[k] == cent_seq[k - 1] + 1, eb_any_len)
                    continue
                if w == "mountain" and len(ph) == 6 and raw_next in DST:
                    for k in range(12):
                        rules[s0 + k] = (f"tz_mtn:{k:02d}", mtn_seq[k], k > 0 and mtn_seq[k] == mtn_seq[k - 1] + 1, eb_any_len)
                    continue
                if w == "pacific" and len(ph) == 7 and ph[5] == "ix" and raw_next in DST:
                    for k in range(14):
                        rules[s0 + k] = (f"tz_pac:{k:02d}", pac_seq[k], k > 0 and pac_seq[k] == pac_seq[k - 1] + 1, eb_any_len)
                    continue
                if w == "daylight" and len(ph) == 5 and raw_next == "time":
                    for k in range(10):
                        rules[s0 + k] = (f"tz_day:{raw_prev}:{k:02d}", day_seq[k], k > 0 and day_seq[k] == day_seq[k - 1] + 1, eb_any_len)
                    continue
                if w == "standard" and len(ph) == 7 and raw_next == "time":
                    is_eos = (float(r0[82]) <= 1.5) and (float(r0[68]) > 0.5)
                    if is_eos:
                        eb = [(82, 0.5, 1.5), (68, 0.5, 1.5), (69, -0.5, 999.0)]
                        for k in range(14):
                            rules[s0 + k] = (f"tz_std_eos:{raw_prev}:{k:02d}", std_eos_seq[k], k > 0, eb)
                    else:
                        eb = [(68, -0.5, 0.5), (82, 0.5, 999.0), (69, -0.5, 999.0)] if float(r0[68]) < 0.5 else [(82, 1.5, 999.0), (69, -0.5, 999.0)]
                        tag_m = "c" if float(r0[68]) < 0.5 else "p"
                        for k in range(14):
                            rules[s0 + k] = (f"tz_std_mid_{tag_m}:{raw_prev}:{k:02d}", std_mid_seq[k],
                                             k > 0 and std_mid_seq[k] == std_mid_seq[k - 1] + 1, eb)
                    continue
                if w == "time" and len(ph) == 3 and raw_prev in DST:
                    is_eos = (float(r0[82]) <= 0.5) and (float(r0[68]) > 0.5)
                    if is_eos:
                        eb = [(82, -0.5, 0.5), (68, 0.5, 1.5), (69, -0.5, 999.0)]
                        e_seq = time_eos_day_seq if raw_prev == "daylight" else time_eos_std_seq
                        for k in range(6):
                            w_stay = (True if k == 0 and raw_prev == "daylight" else (k > 0 and e_seq[k] == e_seq[k - 1] + 1))
                            rules[s0 + k] = (f"tz_time_eos:{raw_prev}:{k:02d}", e_seq[k], w_stay, eb)
                    elif float(r0[68]) < 0.5:
                        eb = [(68, -0.5, 0.5), (82, -0.5, 999.0), (69, -0.5, 999.0)]
                        for k in range(6):
                            rules[s0 + k] = (f"tz_time_mid_c:{raw_prev}:{k:02d}", time_comma_mid_seq[k],
                                             k > 0 and time_comma_mid_seq[k] == time_comma_mid_seq[k - 1] + 1, eb)
                    else:
                        eb = [(82, 0.5, 999.0), (77, 0.5, 999.0), (69, -0.5, 999.0)]
                        for k in range(6):
                            rules[s0 + k] = (f"tz_time_mid_p:{raw_prev}:{k:02d}", time_inphr_mid_seq[k], k > 0, eb)
                    continue

                # 2) Generalized MTCUF upgrades (`NWS_Warning` & `Sioux` + broad NWS/EAS patterns)
                if w == "for" and ph == ["f", "ao", "r"] and is_phr_end and raw_prev in ("warning", "watch", "advisory"):
                    eb = [(68, -0.5, 0.5), (77, -0.5, 0.5), (69, -0.5, 999.0)]
                    for k in range(6):
                        rules[s0 + k] = (f"tom_for_pau:{k:02d}", for_pau_seq[k], k > 0 and for_pau_seq[k] == for_pau_seq[k - 1] + 1, eb)
                    continue
                if w == "has" and ph == ["hh", "ae", "z"] and raw_next == "issued":
                    for k in range(6):
                        rules[s0 + k] = (f"has_iss:{k:02d}", has_iss_has[k], k > 0 and has_iss_has[k] == has_iss_has[k - 1] + 1, eb_any_len)
                    continue
                if w == "issued" and ph == ["ih", "sh", "uw", "dx"] and raw_prev == "has":
                    for k in range(8):
                        w_st = True if k == 0 else (has_iss_iss[k] == has_iss_iss[k - 1] + 1)
                        rules[s0 + k] = (f"iss_has:{k:02d}", has_iss_iss[k], w_st, eb_any_len)
                    continue
                if w in ("cities", "citys") and len(ph) == 5 and raw_next == "of":
                    for k in range(10):
                        rules[s0 + k] = (f"cities_of:{k:02d}", cities_seq[k], k > 0 and cities_seq[k] == cities_seq[k - 1] + 1, eb_any_len)
                    continue
                if w == "of" and ph == ["ah", "v"] and is_phr_end and raw_prev in ("cities", "citys"):
                    eb = [(68, -0.5, 0.5), (77, -0.5, 0.5), (69, -0.5, 999.0)]
                    for k in range(4):
                        rules[s0 + k] = (f"of_pau:{k:02d}", cities_of_seq[k], k > 0 and cities_of_seq[k] == cities_of_seq[k - 1] + 1, eb)
                    continue
                if w == "until" and ph == ["ax", "n", "t", "el"] and is_phr_start:
                    for k in range(8):
                        rules[s0 + k] = (f"until_bos:{k:02d}", until_bos_seq[k], k > 0 and until_bos_seq[k] == until_bos_seq[k - 1] + 1, eb_any_len)
                    continue
                if w == "forty" and ph == ["f", "ao", "r", "dx", "iy"] and raw_next in ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine"):
                    for k in range(10):
                        rules[s0 + k] = (f"forty_mid:{raw_prev}_{raw_next}:{k:02d}", forty_mid_seq[k], k > 0 and forty_mid_seq[k] == forty_mid_seq[k - 1] + 1, eb_any_len)
                    continue
                if w == "twenty" and ph == ["t", "w", "eh", "n", "t", "iy"] and (
                    raw_prev in ("interstate", "highway", "route") or raw_next in ("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "nine")
                ):
                    for k in range(12):
                        rules[s0 + k] = (f"twenty_mid:{raw_prev}_{raw_next}:{k:02d}", twenty_mid_seq[k], k > 0, eb_any_len)
                    continue
                if w == "during" and ph == ["d", "er", "r", "ih", "ng"]:
                    for k in range(10):
                        rules[s0 + k] = (f"during:{k:02d}", during_seq[k], k > 0 and during_seq[k] == during_seq[k - 1] + 1, eb_any_len)
                    continue
                if w == "use" and ph == ["y", "uw", "z"] and is_phr_start:
                    for k in range(6):
                        rules[s0 + k] = (f"use_bos:{k:02d}", use_bos_seq[k], k > 0 and use_bos_seq[k] == use_bos_seq[k - 1] + 1, eb_any_len)
                    continue
                if w == "areas" and ph == ["eh", "r", "iy", "ax", "z"] and is_phr_end and raw_prev in ("these", "those", "lying", "affected"):
                    eb = [(68, -0.5, 1.5), (69, -0.5, 999.0), (77, -0.5, 0.5), (80, -0.5, 999.0), (82, -0.5, 999.0)]
                    for k in range(10):
                        rules[s0 + k] = (f"areas_eos:{raw_prev}:{k:02d}", areas_eos_seq[k], k > 0 and areas_eos_seq[k] == areas_eos_seq[k - 1] + 1, eb)
                    continue
                if w == "area" and ph == ["eh", "r", "iy", "ax"] and is_phr_end:
                    eb = [(68, -0.5, 1.5), (69, -0.5, 999.0), (77, -0.5, 0.5), (80, -0.5, 999.0), (82, -0.5, 999.0)]
                    for k in range(8):
                        rules[s0 + k] = (f"area_eos:{raw_prev}:{k:02d}", area_eos_seq[k], k > 0 and area_eos_seq[k] == area_eos_seq[k - 1] + 1, eb)
                    continue
                if w == "paisley" and ph == ["p", "ey", "z", "l", "iy"] and is_phr_start and is_phr_end:
                    eb_ps = [(68, -0.5, 1.5), (69, -0.5, 999.0), (77, -0.5, 0.5), (78, -0.5, 0.5), (80, -0.5, 999.0), (82, -0.5, 999.0)]
                    for k in range(10):
                        rules[s0 + k] = (f"paisley:{k:02d}", paisley_seq[k], k > 0 and paisley_seq[k] == paisley_seq[k - 1] + 1, eb_ps)
                    continue
                if w == "indicated" and ph == ["ih", "n", "d", "ix", "k", "ey", "dx", "ix", "dx"] and raw_prev == "radar":
                    for k in range(18):
                        rules[s0 + k] = (f"radar_ind:{k:02d}", indic_seq[k], k > 0 and indic_seq[k] == indic_seq[k - 1] + 1, eb_any_len)
                    continue
                if w == "western" and ph == ["w", "eh", "s", "t", "er", "n"] and raw_next in ("avenue", "boundary"):
                    for k in range(12):
                        rules[s0 + k] = (f"western:{raw_prev}_{raw_next}:{k:02d}", western_seq[k], k > 0 and western_seq[k] == western_seq[k - 1] + 1, eb_any_len)
                    continue
                if w == "avenue" and ph == ["ae", "v", "ix", "n", "uw"] and not is_phr_end:
                    for k in range(10):
                        rules[s0 + k] = (f"avenue_mid:{k:02d}", avenue_mid_seq[k], k > 0 and avenue_mid_seq[k] == avenue_mid_seq[k - 1] + 1, eb_any_len)
                    continue
                if w == "advised" and ph == ["ax", "d", "v", "ay", "z", "d"]:
                    for k in range(12):
                        rules[s0 + k] = (f"advised:{k:02d}", advised_seq[k], k > 0 and advised_seq[k] == advised_seq[k - 1] + 1, eb_any_len)
                    continue
                if w == "falls" and ph == ["f", "ao", "l", "z"] and raw_prev in ("sioux", "of"):
                    for k in range(8):
                        rules[s0 + k] = (f"falls:{k:02d}", falls_seq[k], k > 0, [(69, -0.5, 999.0)])
                    continue

                # 3) Generalized `.s2m` Rulebook matcher (picks most specific `(pv, nx)` match whose classes match `ph`!)
                best_s2m = None
                best_sp = -1
                for wr, pvr, nxr, ur in s2m_rules:
                    if wr != w or len(ur) != 2 * len(ph):
                        continue
                    pv_ok = (pvr == "*") or (pvr == prev_w) or (pvr != "^" and pvr == raw_prev)
                    nx_ok = (nxr == "*") or (nxr in ("$", "$.") and is_phr_end) or (nxr not in ("$", "$.") and nxr == next_w)
                    if not (pv_ok and nx_ok):
                        continue
                    # Verify every half-phone class matches!
                    cls_ok = all(labels[int(cls_arr[ur[k]]) >> 1] == ph[k // 2] and (int(cls_arr[ur[k]]) & 1) == (k & 1) for k in range(len(ur)))
                    if not cls_ok:
                        continue
                    sp_score = (2 if pvr != "*" else 0) + (2 if nxr != "*" else 0)
                    if sp_score > best_sp:
                        best_sp = sp_score
                        best_s2m = (pvr, nxr, ur)
                if best_s2m is not None:
                    pvr, nxr, ur = best_s2m
                    eb_s = [(68, -0.5, 1.5), (69, -0.5, 999.0), (77, -0.5, 0.5), (80, -0.5, 999.0), (82, -0.5, 999.0)] if nxr in ("$", "$.") else eb_any_len
                    if pvr == "^":
                        eb_s = eb_s + [(78, -0.5, 0.5)]
                    for k in range(len(ur)):
                        rules[s0 + k] = (f"s2m:{w}:{pvr}_{nxr}:{k:02d}", ur[k],
                                         k > 0 and ur[k] == ur[k - 1] + 1 and bool(cont_arr[ur[k]]), eb_s)
            return rules

        specs = [
            # Sacred Smooth4 templates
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
            "Expect scattered showers and isolated thunderstorms after midnight.",
            "Cloudy with scattered showers this evening, then clearing overnight.",
            "Scattered showers will develop ahead of the cold front this afternoon.",
            "A chance of scattered showers, mainly before noon.",
            "Isolated to scattered showers are possible across the area.",
            # Timezones EOS + MID (with proper colons!)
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
            "Until 4:00 AM Eastern Standard Time.",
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
            "At 8:15 PM Eastern Daylight Time, severe thunderstorms were located along a line from Canton to Akron moving east at 40 miles per hour.",
            "At 10:30 AM Eastern Daylight Time, Doppler radar indicated a severe thunderstorm.",
            "At 7:45 PM Central Daylight Time, a confirmed tornado was located near Canton, moving northeast at 45 miles per hour toward Peoria.",
            "At 9:15 AM Central Daylight Time, heavy rain was falling across the region.",
            "At 6:15 PM Mountain Daylight Time, Doppler radar indicated a storm.",
            "At 5:30 PM Pacific Daylight Time, a flash flood warning remains in effect.",
            "The watch continues until 5:00 PM Pacific Daylight Time, and until 4:00 PM Alaska Daylight Time.",
            "At 4:00 PM Alaska Daylight Time, gusty winds were reported along the coast.",
            "At 7:45 AM Eastern Standard Time, light snow was falling.",
            "At 3:04 AM Eastern Standard Time, National Weather Service Doppler radar indicated a severe thunderstorm capable of producing a tornado 10 miles west of Lady Lake.",
            "At 9:00 PM Eastern Standard Time, skies were mostly cloudy.",
            "At 9:30 PM Central Standard Time, skies were cloudy.",
            "At 8:00 AM Central Standard Time, fog was reducing visibility.",
            "At 6:15 PM Mountain Standard Time, radar indicated snow squalls.",
            "At 5:00 PM Pacific Standard Time, rain was spreading inland.",
            "At 3:00 PM Hawaii Standard Time, trade winds were breezy.",
            "At 9:00 PM Atlantic Standard Time, rain was moving ashore.",
            "Repeating, a severe thunderstorm warning has been issued until 7:45 PM Central Daylight Time for the following counties.",
            "A tornado watch remains in effect until 9:00 PM Eastern Daylight Time for northern Ohio.",
            "At 8:00 PM Eastern Daylight Time radar indicated strong rotation.",
            "At 7:00 PM Central Daylight Time observations showed gusty winds.",
            "At 8:00 AM Eastern Standard Time observations showed freezing drizzle.",
            "At 7:00 AM Central Standard Time temperatures were in the twenties.",
            "At 6:00 AM Mountain Standard Time snow was accumulating rapidly.",
            "At 5:00 AM Pacific Standard Time coastal rain was intensifying.",
            # Generalized NWS Warning + EAS CEM / Civil Emergency templates (covering `nws_warning`, `sioux`, & general `.s2m` rules!)
            "The National Weather Service in Melbourne has issued a tornado warning for... northern Lake County in east central Florida.",
            "The National Weather Service in Norman has issued a tornado warning for... central Cleveland County.",
            "The National Weather Service in Chicago has issued a severe thunderstorm warning for... northern Cook County.",
            "This includes the cities of... Paisley... Lisbon... Lake Griffin... Lady Lake... The Villages... Emeralda... until 4:00 AM Eastern Standard Time.",
            "This includes the cities of... Norman... Moore... and Noble.",
            "This storm was moving east northeast at 50 miles per hour.",
            "Moving northeast at 50 miles per hour.",
            "The tornado will be near... Lady Lake and The Villages by 3:15 AM Eastern Standard Time... Paisley by 3:45 AM Eastern Standard Time...",
            "The safest place to be during a tornado is in a strong building on the lowest floor... in an interior room such as a bathroom or closet.",
            "Keep away from windows. Get under a workbench or other piece of sturdy furniture. Use blankets or pillows to cover your body.",
            "This is a radar indicated threat.",
            "Seek shelter now in a sturdy building on the lowest floor, away from windows.",
            "The following message is transmitted at the request of the South Dakota Emergency Management Agency Sioux Falls South Dakota.",
            "The following message is transmitted at the request of the Texas Department of Public Safety.",
            "Sioux Falls residents west of Interstate 29 must stop water usage immediately.",
            "Please stop flushing toilets... washing clothes... and using showers.",
            "Only use water for drinking purposes.",
            "There is an issue with the sanitary sewer system... which may cause sewer backups in the affected area.",
            "Potential sewer backups will occur from an area bounded to the north... from the North Minnesota Avenue water plant... to the south by 26th Street.",
            "The eastern boundary is along Minnesota Avenue and the western boundary along Western Avenue.",
            "Residents in the affected area should work to move critical items from their basements... to higher elevations until public works can fix the problem.",
            "In addition... sanitary sewage is being discharged into the Big Sioux River south of West 12th Street.",
            "Residents should stay out of the Big Sioux River and parks adjacent to the river... including bike trails.",
            "Discharges into Covell Lake and overland north of Falls Park are also occurring. Residents are advised to stay out of these areas.",
            "Residents in low lying areas are advised to move to higher ground immediately.",
            "Until tomorrow morning, forty counties and twenty towns remain under the advisory.",
            "Heavy rain will continue during the overnight hours across western counties, and falls are possible near Park Avenue.",
            "Use caution when driving near flooded areas.",
            "Until 4:00 AM Eastern Standard Time...",
            "Until 8:15 PM Eastern Daylight Time...",
            "Until 9:30 PM Central Daylight Time...",
            "Until 6:00 PM Mountain Standard Time...",
            "Until 5:00 PM Pacific Standard Time...",
            "Until 4:00 PM Alaska Standard Time...",
            "Until 3:00 PM Hawaii Standard Time...",
            "Until 9:00 PM Atlantic Standard Time...",
            "Until 8:00 PM Central Standard Time...",
            (ROOT / "examples/nws_warning.txt").read_text(encoding="utf-8").strip(),
            (ROOT / "examples/sioux.txt").read_text(encoding="utf-8").strip(),
        ]
        resolver = res_tom
    else:
        # Sacred Smooth3 sequences on CrysMara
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
        ton_dx_10 = [79758, 79759, 278608, 278609, 324202, 324203, 324204, 324205, 324206, 324207]  # Pre-vowel flapped `tonight on/and/in`!
        ovrn_12 = [389688, 389689, 251074, 251075, 251076, 251077, 87332, 87333, 87334, 87335, 87336, 87337]
        sched_12 = list(range(204892, 204904))
        put_med = [102048, 102049, 248596, 248597, 265360, 265361, 127722, 127723, 203734, 203735, 203736, 203737]
        put_eos = [286732, 286733, 286734, 286735, 265360, 265361, 296934, 296935, 331700, 331701, 331702, 331703]

        # Smoothness-verified MTCUF sequences for `Wisconsin_CDW` & general EAS headers on CrysMara
        trans_20 = (list(range(301116, 301122)) + list(range(172802, 172806)) +
                    list(range(374340, 374350)))  # 2.1.5 `transmitted`: 170ms `ae` (`trans-`=430ms vs 350ms, +6.10z MTCUF)!
        wisc_18 = [99476, 99477, 99478, 99479, 176594, 176595, 176596, 176597,
                   226248, 226249, 226250, 226251, 226252, 226253, 226254, 226255, 226256, 226257]
        wisc_mid_18 = [75460, 75461, 75462, 75463, 80942, 80943, 80944, 80945,
                       89824, 89825, 89826, 89827, 388416, 388417, 388418, 388419, 388420, 388421]  # Clean 2.1.5 MID `Wisconsin` (+6.64z, 0 `/s/` bleed)!
        you_are_you = [51240, 51241, 51242, 51243]
        you_are_are = [51244, 51245, 51246, 301113]
        stranded_16 = list(range(301114, 301128)) + [51066, 51067]
        be_able_be = [258438, 88297, 88298, 88299]
        to_reach_to = [177588, 177589, 177590, 177591]
        run_bos_6 = list(range(116894, 116900))
        your_veh_4 = [381816, 381817, 381818, 381819]
        on_all_on = [294046, 294047, 294048, 294049]
        on_all_all = [372118, 372119, 345534, 345535]

        for sq in (for_rise_seq, nat_seq, urg_seq, thun_18 + [101462, 101463], lou_14, pitt_14, cook_6,
                   midn_12, ton_10, ton_dx_10, ovrn_12, sched_12, put_med, put_eos,
                   trans_20, wisc_18, wisc_mid_18, you_are_you + you_are_are + stranded_16, be_able_be, to_reach_to,
                   run_bos_6 + your_veh_4, on_all_on + on_all_all):
            add_seq_pairs(sq)

        def res_donna(words, F_slots):
            rules = {}
            nw = len(words)
            for wi, (w, ph, s0) in enumerate(words):
                if s0 >= len(F_slots) or F_slots[s0] is None:
                    continue
                r0 = F_slots[s0][1][0]
                is_phr_start = (float(r0[78]) <= 0.5)
                is_phr_end = (float(r0[77]) <= 0.5)
                prev_w = "^" if is_phr_start else words[wi - 1][0]
                next_w = "$" if is_phr_end else words[wi + 1][0]
                raw_prev = words[wi - 1][0] if wi > 0 else "^"
                raw_next = words[wi + 1][0] if wi + 1 < nw else "$"
                eb_any_len = [(68, -0.5, 1.5), (69, -0.5, 999.0), (80, -0.5, 999.0), (82, -0.5, 999.0)]

                # 1) Sacred Smooth3 CrysMara rules (highest priority!)
                if w == "for" and ph == ["f", "ao", "r"] and raw_prev in ("warning", "watch", "advisory") and float(r0[77]) <= 0.5 and float(r0[68]) < 0.5:
                    eb = [(68, -0.5, 0.5), (77, -0.5, 0.5), (69, -0.5, 999.0)]
                    for k in range(6):
                        rules[s0 + k] = (f"for_rise:{k:02d}", for_rise_seq[k], k > 0, eb)
                    continue
                if wi == 0 and w == "the" and ph == ["dh", "ix"] and nw > 1 and raw_next == "national":
                    for k in range(4):
                        rules[s0 + k] = (f"the:{k:02d}", the_seq[k], k > 0, eb_any_len)
                    continue
                if wi == 1 and w == "national" and raw_prev == "the" and len(ph) == 6:
                    for k in range(12):
                        rules[s0 + k] = (f"nat:{k:02d}", nat_seq[k], k > 0 and nat_seq[k] == nat_seq[k - 1] + 1, eb_any_len)
                    continue
                if w == "urgent" and len(ph) == 5 and raw_next == "weather":
                    for k in range(10):
                        rules[s0 + k] = (f"urg:{k:02d}", urg_seq[k], k > 0 and urg_seq[k] == urg_seq[k - 1] + 1, [(69, -0.5, 999.0)])
                    continue
                if w == "weather" and len(ph) == 4 and raw_prev == "urgent":
                    for k in range(8):
                        rules[s0 + k] = (f"wea:{k:02d}", wea_seq[k], k > 0, [(69, -0.5, 999.0)])
                    continue
                if w == "message" and len(ph) == 5 and raw_prev == "weather":
                    for k in range(10):
                        rules[s0 + k] = (f"msg:{k:02d}", msg_seq[k], k > 0, [(69, -0.5, 999.0)])
                    continue
                if w in ("thunderstorm", "thunderstorms") and len(ph) >= 10 and ph[:5] == ["th", "ah", "n", "d", "er"]:
                    for k, u_want in enumerate(thun_18):
                        rules[s0 + k] = (f"thu:{k:02d}", u_want, k > 0 and thun_18[k] == thun_18[k - 1] + 1, [(69, -0.5, 999.0)])
                    if w == "thunderstorm":
                        rules[s0 + 18] = ("thu_sg:18", 101462, True, [(69, -0.5, 999.0)])
                        rules[s0 + 19] = ("thu_sg:19", 101463, True, [(69, -0.5, 999.0)])
                    continue
                if w == "pittsburgh" and len(ph) == 7:
                    for k in range(14):
                        rules[s0 + k] = (f"pitt:{k:02d}", pitt_14[k], k > 0 and pitt_14[k] == pitt_14[k - 1] + 1, [(69, -0.5, 999.0)])
                    continue
                if w == "louisburg" and len(ph) == 7:
                    for k in range(14):
                        rules[s0 + k] = (f"lou:{k:02d}", lou_14[k], k > 0 and lou_14[k] == lou_14[k - 1] + 1, [(69, -0.5, 999.0)])
                    continue
                if w == "cook" and ph == ["k", "uh", "k"]:
                    for k in range(6):
                        rules[s0 + k] = (f"cook:{k:02d}", cook_6[k], k > 0, [(69, -0.5, 999.0)])
                    continue
                if w == "midnight" and len(ph) == 6 and ph[:5] == ["m", "ih", "d", "n", "ay"]:
                    sub_t = "dx" if ph[5] == "dx" else "t"
                    for k in range(12):
                        rules[s0 + k] = (f"midn_{sub_t}:{k:02d}", midn_12[k], k > 0 and midn_12[k] == midn_12[k - 1] + 1, [(69, -0.5, 999.0)])
                    continue
                if w == "tonight" and ph == ["t", "ax", "n", "ay", "t"]:
                    for k in range(10):
                        rules[s0 + k] = (f"ton_t:{k:02d}", ton_10[k], k > 0, [(69, -0.5, 999.0)])
                    continue
                if w == "tonight" and ph == ["t", "ax", "n", "ay", "dx"]:
                    # Pre-vowel flapped `tonight on/and/in` (MTCUF +3.62z on `wisconsin_cdw` + CORPUS_MID n=3!)
                    for k in range(10):
                        rules[s0 + k] = (f"ton_dx:{k:02d}", ton_dx_10[k], k > 0 and ton_dx_10[k] == ton_dx_10[k - 1] + 1, eb_any_len)
                    continue
                if w == "overnight" and ph == ["ow", "v", "er", "n", "ay", "t"]:
                    for k in range(12):
                        rules[s0 + k] = (f"ovrn:{k:02d}", ovrn_12[k], k > 0 and ovrn_12[k] == ovrn_12[k - 1] + 1, [(69, -0.5, 999.0)])
                    continue
                if w == "schedule" and ph == ["s", "k", "eh", "jh", "uw", "l"]:
                    for k in range(12):
                        rules[s0 + k] = (f"sched:{k:02d}", sched_12[k], k > 0 and k != 8, [(69, -0.5, 999.0)])
                    continue
                if w == "putnam" and len(ph) == 6:
                    is_eos = (float(r0[82]) <= 0.5)
                    p_seq = put_eos if is_eos else put_med
                    eb = [(82, -0.5, 0.5), (69, -0.5, 999.0)] if is_eos else [(82, 0.5, 999.0), (69, -0.5, 999.0)]
                    ptag = "eos" if is_eos else "med"
                    for k in range(12):
                        rules[s0 + k] = (f"put_{ptag}:{k:02d}", p_seq[k], k > 0 and p_seq[k] == p_seq[k - 1] + 1, eb)
                    continue

                # 2) Generalized MTCUF upgrades (`Wisconsin_CDW` + EAS patterns)
                if w == "transmitted" and len(ph) == 10 and ph[:6] == ["t", "r", "ae", "n", "z", "m"]:
                    eb_t = [(68, -0.5, 1.5), (69, -0.5, 999.0), (80, -0.5, 999.0), (82, -0.5, 999.0)]
                    for k in range(20):
                        rules[s0 + k] = (f"trans:{raw_prev}_{ph[9]}_{raw_next}:{k:02d}", trans_20[k],
                                         k > 0 and trans_20[k] == trans_20[k - 1] + 1 and bool(cont_arr[trans_20[k]]), eb_t)
                    continue
                if w == "wisconsin" and len(ph) == 9 and is_phr_end:
                    eb_w = [(68, -0.5, 1.5), (69, -0.5, 999.0), (77, -0.5, 0.5), (80, -0.5, 999.0), (82, -0.5, 999.0)]
                    for k in range(18):
                        rules[s0 + k] = (f"wisc_eos:{k:02d}", wisc_18[k], k > 0 and wisc_18[k] == wisc_18[k - 1] + 1, eb_w)
                    continue
                if w == "wisconsin" and len(ph) == 9 and not is_phr_end:
                    eb_wm = [(68, -0.5, 1.5), (69, -0.5, 999.0), (77, 0.5, 999.0), (80, -0.5, 999.0), (82, -0.5, 999.0)]
                    for k in range(18):
                        rules[s0 + k] = (f"wisc_mid:{raw_prev}_{ph[1]}_{ph[7]}_{raw_next}:{k:02d}", wisc_mid_18[k],
                                         k > 0 and wisc_mid_18[k] == wisc_mid_18[k - 1] + 1 and bool(cont_arr[wisc_mid_18[k]]), eb_wm)
                    continue
                if w == "you" and ph == ["y", "uw"] and raw_next == "are":
                    for k in range(4):
                        rules[s0 + k] = (f"you_are_y:{k:02d}", you_are_you[k], k > 0, eb_any_len)
                    continue
                if w == "be" and ph == ["b", "iy"] and raw_prev == "not" and raw_next == "able":
                    for k in range(4):
                        rules[s0 + k] = (f"be_able:{k:02d}", be_able_be[k], k > 0 and be_able_be[k] == be_able_be[k - 1] + 1, eb_any_len)
                    continue
                if w == "to" and ph == ["t", "ax"] and raw_prev == "able":
                    for k in range(4):
                        rules[s0 + k] = (f"able_to:{k:02d}", to_reach_to[k], k > 0, eb_any_len)
                    continue
                if w == "run" and ph == ["r", "ah", "n"] and is_phr_start and raw_next == "your":
                    for k in range(6):
                        rules[s0 + k] = (f"run_bos:{k:02d}", run_bos_6[k], k > 0, eb_any_len)
                    continue
                if w == "your" and ph == ["y", "ao", "r"] and raw_prev == "run":
                    for k in range(4):
                        rules[s0 + k] = (f"run_your:{k:02d}", your_veh_4[k], k > 0, eb_any_len)
                    continue
                if w == "on" and ph == ["aa", "n"] and raw_next == "all":
                    for k in range(4):
                        rules[s0 + k] = (f"on_all_o:{k:02d}", on_all_on[k], k > 0, eb_any_len)
                    continue
                if w == "all" and ph == ["ao", "l"] and raw_prev == "on" and raw_next == "roads":
                    for k in range(4):
                        rules[s0 + k] = (f"on_all_a:{k:02d}", on_all_all[k], k > 0 and on_all_all[k] == on_all_all[k - 1] + 1, eb_any_len)
                    continue

                # 3) Generalized `.s2m` Rulebook matcher
                best_s2m = None
                best_sp = -1
                for wr, pvr, nxr, ur in s2m_rules:
                    if wr != w or len(ur) != 2 * len(ph):
                        continue
                    pv_ok = (pvr == "*") or (pvr == prev_w) or (pvr != "^" and pvr == raw_prev)
                    nx_ok = (nxr == "*") or (nxr in ("$", "$.") and is_phr_end) or (nxr not in ("$", "$.") and nxr == next_w)
                    if not (pv_ok and nx_ok):
                        continue
                    cls_ok = all(labels[int(cls_arr[ur[k]]) >> 1] == ph[k // 2] and (int(cls_arr[ur[k]]) & 1) == (k & 1) for k in range(len(ur)))
                    if not cls_ok:
                        continue
                    sp_score = (2 if pvr != "*" else 0) + (2 if nxr != "*" else 0)
                    if sp_score > best_sp:
                        best_sp = sp_score
                        best_s2m = (pvr, nxr, ur)
                if best_s2m is not None:
                    pvr, nxr, ur = best_s2m
                    eb_s = [(68, -0.5, 1.5), (69, -0.5, 999.0), (77, -0.5, 0.5), (80, -0.5, 999.0), (82, -0.5, 999.0)] if nxr in ("$", "$.") else eb_any_len
                    if pvr == "^":
                        eb_s = eb_s + [(78, -0.5, 0.5)]
                    for k in range(len(ur)):
                        rules[s0 + k] = (f"s2m:{w}:{pvr}_{nxr}:{k:02d}", ur[k],
                                         k > 0 and ur[k] == ur[k - 1] + 1 and bool(cont_arr[ur[k]]), eb_s)
            return rules

        specs = [
            # Sacred Smooth3 CrysMara templates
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
            "Heavy snow is expected across Cook and Will counties tonight.",
            "Residents of Cook County should monitor local forecasts.",
            "Captain Cook sailed across the Pacific Ocean.",
            "The National Weather Service in Pittsburgh has issued a severe thunderstorm warning for southeastern Putnam County.",
            "The National Weather Service in Pittsburgh has issued a tornado warning.",
            "Severe thunderstorms were located along a line from Pittsburgh to Louisburg.",
            "Locations impacted include Pittsburgh, Louisburg, and Putnam.",
            "Heavy rain will spread from Louisburg north toward Pittsburgh this evening.",
            "Travelers between Pittsburgh and Putnam should prepare for delays.",
            "Skies over Pittsburgh will clear overnight.",
            "The National Weather Service in Chicago has issued a severe thunderstorm warning.",
            "The National Weather Service in Sullivan has issued a severe thunderstorm warning for Milwaukee County.",
            "The National Weather Service in Cleveland has issued a flash flood warning.",
            "The National Weather Service in Wilmington has issued a winter weather advisory.",
            "Urgent weather message.",
            "Urgent weather message for the following counties in Ohio, Putnam, and Hancock.",
            "Urgent weather message for the following counties in Pennsylvania, Allegheny, and Washington.",
            "The following is an urgent weather message from the National Weather Service.",
            "A severe thunderstorm watch remains in effect until 9:00 PM.",
            "Damaging winds and large hail are likely with these severe thunderstorms.",
            "Severe thunderstorms are moving from Louisburg toward Putnam.",
            "Heavy rain is approaching Putnam.",
            "Severe thunderstorms are moving east across Putnam County at 40 miles per hour.",
            "Showers and thunderstorms are likely after midnight, with lows in the forties.",
            "Rain will taper off after midnight and skies will gradually clear.",
            "Patchy fog will develop around midnight and persist through daybreak.",
            "Winds will diminish before midnight.",
            "The midnight observations showed light snow.",
            "Locally heavy rainfall is possible tonight, especially south of the interstate.",
            "Colder air will filter into the region overnight.",
            "The project finished two days ahead of schedule.",
            "Trains are running on a normal schedule today.",
            "Crews are working ahead of schedule, despite the weather.",
            # Generalized EAS Civil Danger / Blizzard + `.s2m` templates (`wisconsin_cdw` + broad Donna contexts!)
            "The following message is transmitted at the request of the Wisconsin Emergency Management Agency Milwaukee Sullivan Wisconsin.",
            "The following message is transmitted at the request of the Illinois Emergency Management Agency.",
            "This urgent message is transmitted at the request of local law enforcement.",
            "A civil emergency message was transmitted at the request of state officials.",
            "An emergency alert is transmitted by the Wisconsin Department of Transportation.",
            "The warning was transmitted on all local broadcast frequencies.",
            "Heavy snow will spread across Wisconsin and northern Illinois tonight.",
            "Residents in Wisconsin should prepare for blizzard conditions.",
            "Travelers from Wisconsin to Minnesota will encounter blowing snow.",
            "Driving is extremely hazardous tonight on all roads in southern Wisconsin.",
            "Travel will become very hazardous tonight across northern Indiana.",
            "Snow and blowing snow are expected tonight in southern Wisconsin.",
            "If you become stranded... emergency vehicles may not be able to reach you.",
            "If you become stranded, stay with your car and wait for rescue crews.",
            "If you are stranded... do not leave your vehicle.",
            "If you are stranded, remain inside and keep warm.",
            "Run your vehicle 10 minutes per hour... and crack a downwind window for ventilation.",
            "Run your heater sparingly to conserve fuel.",
            "The following impacts are expected. Freezing rain and heavy rainfall will create a hazard.",
            "Ice accumulation is possible along the interstate near Madison and Rapid City.",
            "Skies will become mostly cloudy, with strong winds and damaged trees.",
            "Officials warn that rescue crews may not be able to reach stranded motorists on all roads in Wisconsin.",
            (ROOT / "examples/wisconsin_cdw.txt").read_text(encoding="utf-8").strip(),
        ]
        resolver = res_donna

    # Generate 2 carrier templates of different prefix/suffix lengths for every `(wr, pvr, nxr)` in `s2m_rules`
    # so `cand_split_cols` (`75..78, 80, 82`) generalize across arbitrary clause lengths!
    for wr, pvr, nxr, _ in s2m_rules:
        pv_s = "" if pvr in ("*", "^") else (pvr + " ")
        if nxr in ("$", "$."):
            nx_short, nx_long = ".", "."
        elif nxr != "*":
            nx_short = f" {nxr} now."
            nx_long = f" {nxr} across the entire warning area this evening."
        else:
            nx_short = " today."
            nx_long = " across the entire warning area this evening."
        if pvr == "^":
            p_short, p_long = "", ""
        else:
            p_short = "Officials report "
            p_long = "National Weather Service meteorologists strongly emphasize that "
        s_a = (p_short + pv_s + wr + nx_short).strip()
        s_b = (p_long + pv_s + wr + nx_long).strip()
        specs.append(s_a[0].upper() + s_a[1:])
        if s_b != s_a:
            specs.append(s_b[0].upper() + s_b[1:])

    lid_map = {nm: i for i, nm in enumerate(labels)}
    pau_id = lid_map.get("pau", 32)
    missing_cands = Counter()

    for txt in specs:
        h_key = hashlib.sha1(txt.encode("utf-8")).hexdigest()[:14]
        fe_p = spec_cache / f"s5h_{spk}_{h_key}.fe"
        tg_p = spec_cache / f"s5h_{spk}_{h_key}.npy"
        extract_fe_and_tg(voice_dir, base_s215, txt, fe_p, tg_p)
        fe_raw_txt = fe_p.read_text(encoding="utf-8")
        words = parse_fe_words(fe_raw_txt)
        phrases_fe, _ = fe_phrases_and_words(fe_raw_txt)
        _, slots = load_dumped_feats(base_s215, fe_p, tg_p)
        s_rules = resolver(words, slots)

        # Record `(l_id, c_cls, r_id, want_u)` for any slot whose `want_u` missed `cand` so Pass 2 un-prunes it!
        slot_to_lcr = {}
        for buf in phrases_fe:
            phs_flat = [p for _, ps, _ in buf for p in ps]
            sb = 2 * buf[0][2]
            for pi_i, p_nm in enumerate(phs_flat):
                cid = lid_map.get(p_nm, -1)
                lid = lid_map.get(phs_flat[pi_i - 1], pau_id) if pi_i > 0 else pau_id
                rid = lid_map.get(phs_flat[pi_i + 1], pau_id) if pi_i + 1 < len(phs_flat) else pau_id
                if cid >= 0:
                    slot_to_lcr[sb + 2 * pi_i] = (lid, cid * 2, rid)
                    slot_to_lcr[sb + 2 * pi_i + 1] = (lid, cid * 2 + 1, rid)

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
                if s_i in slot_to_lcr:
                    lid, ccls, rid = slot_to_lcr[s_i]
                    extra_list_triples.append((lid, ccls, rid, int(want_u)))
                continue
            ci = int(hits[0])
            key = (rkey, int(want_u))
            if key not in rule_rows:
                rule_rows[key] = ([], want_stay, eb)
            rule_rows[key][0].append(F[ci:ci + 1])

    if missing_cands:
        print(f"  [{spk}] Pass-1 candidate misses: {len(missing_cands)} slots ({dict(list(missing_cands.items())[:8])})", flush=True)

    F_anc = clean_z(np.vstack([F_anc_base] + extra_neg_rows[:450]))
    anc_by_cls = {}
    cls_int = np.rint(F_anc[:, 43]).astype(np.int32)
    for c_i in np.unique(cls_int):
        anc_by_cls[int(c_i)] = F_anc[cls_int == c_i]

    stay_boxes, unit_boxes, entry_boxes = [], [], []
    leaked = 0
    dup_s2m = 0
    accepted_by_uid = defaultdict(list)
    cand_split_cols = INVARIANT_CAND_COLS + (68, 69, 80, 82)

    # Sort Sacred & explicit MTCUF rules BEFORE `s2m:` rules so Sacred boxes always take precedence!
    sorted_items = sorted(rule_rows.items(), key=lambda kv: (1 if kv[0][0].startswith("s2m:") else 0, kv[0][0], kv[0][1]))
    for (rkey, uid), (vecs, want_stay, extra_b) in sorted_items:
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
        if not np.all(ok_pos):
            if rkey.startswith("s2m:"):
                leaked += 1
                continue
            raise AssertionError(f"Box failed own positive rows on {rkey}")

        cur_bm = {int(f): (float(lo), float(hi)) for f, lo, hi in bounds}
        if rkey.startswith("s2m:"):
            if any(not any((f in pbm) and (cur_bm[f][1] <= pbm[f][0] or pbm[f][1] <= cur_bm[f][0]) for f in cur_bm)
                   for pbm in accepted_by_uid[uid]):
                dup_s2m += 1
                continue
        accepted_by_uid[uid].append(cur_bm)

        unit_boxes.append((bounds, +45.0))
        entry_boxes.append((bounds, +26.0))
        if want_stay:
            stay_boxes.append((bounds, -10.5))

    st_t = compile_boxes_to_packed_trees(stay_boxes)
    un_t = compile_boxes_to_packed_trees(unit_boxes)
    en_t = compile_boxes_to_packed_trees(entry_boxes)
    add2_pos_rows = np.vstack([np.vstack(v[0]) for v in rule_rows.values()]) if rule_rows else np.zeros((0, F_anc.shape[1]), dtype=np.float32)
    print(f"  [{spk}] Add2+S2M compiled {len(unit_boxes)} target boxes ({len(stay_boxes)} stay, skipped {leaked} anchor-overlap, {dup_s2m} dup-s2m) "
          f"into {len(un_t)}/{len(en_t)}/{len(st_t)} packed trees!", flush=True)
    return st_t, un_t, en_t, explicit_pairs, extra_list_triples, add2_pos_rows


def build_smooth5_voice(spk: str):
    print(f"\n=======================================================", flush=True)
    print(f"=== Building Smooth5 + Generalized MTCUF Model: {spk.upper()} ===", flush=True)
    print(f"=======================================================", flush=True)
    if spk == "tom":
        vd_path = S2LAB / "restore_c2/voice/all"
        voice_dir = ROOT / "en-US/tomnoaa"
        base_chain = S2LAB / "s215model/restored_c6/chain"
        base_props = S2LAB / "s215model/restored_c6/props"
        base_bundle_p = S2LAB / "s215model/restored_c6d_bulk1/golden/bundle.npz"
        orig_keep_p = base_bundle_p
        out_dir = S2LAB / "s215model/restored_c6d_smooth5"
        out_cut = out_dir
        out_s215 = out_dir / "tomnoaa.s215"
        clean_dense, clean_fe, clean_tg = S2LAB / "dense/tom_restored_c21_alts", S2LAB / "swife/tom", S2LAB / "tgt/tom"
        extra_dense, extra_fe = S2LAB / "archive/restored_c3_dense", S2LAB / "archive/restored_c3_fe"
        train_n = 1200
        dev_slice = (1200, 1230)
        cache_dir = S2LAB / "additive_cache/tom_bulk_v2"
        wav_npz = cache_dir / "wav_jt_reprice.npz"
        lm_npz = cache_dir / "landmines.npz"
        bL, jtb, wJ, jtc, wF, wFree, wLow = 1.85, 1.35, 1.15, 9.2, 1.90, 0.62, 1.25
        dz_mid, dz_it, dz_ie, dz_syl, u_med, u_long = 0.70, 1.00, 0.45, 0.30, 0.50, 0.95
        mw, dw, nw, son_p = 0.24, 0.32, 0.40, 0.20
        sacred_words = {
            "locations", "include", "children", "scattered", "showers", "tornado",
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
        out_dir = S2LAB / "s215model/donna_v8_smooth5"
        out_cut = S2LAB / "s215model/donna_v8_smooth5_cut"
        out_s215 = out_cut / "crysmara.s215"
        clean_dense, clean_fe, clean_tg = S2LAB / "dense/donna_cm_b2_alts", S2LAB / "swife/donna_b", S2LAB / "tgt/donna_b"
        extra_dense, extra_fe = S2LAB / "archive/donna_v8_dense", S2LAB / "archive/donna_v8_fe"
        train_n = 230
        dev_slice = (230, 254)
        cache_dir = S2LAB / "additive_cache/donna_bulk_v2"
        wav_npz = cache_dir / "wav_jt_reprice.npz"
        lm_npz = cache_dir / "landmines.npz"
        bL, jtb, wJ, jtc, wF, wFree, wLow = 1.85, 1.25, 0.95, 10.8, 2.05, 0.65, 1.08
        dz_mid, dz_it, dz_ie, dz_syl, u_med, u_long = 0.82, 1.15, 0.48, 0.34, 0.60, 1.10
        mw, dw, nw, son_p = 0.34, 0.48, 0.58, 0.26
        sacred_words = {
            "for", "urgent", "pittsburgh", "louisburg",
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
    w_bt = np.load(wav_npz)
    wav_B = (w_bt["m_e0"], w_bt["m_s0"], w_bt["rms_e"], w_bt["rms_s"])

    # Step A: Build initial un-pruned base bundle (`list_units` + `jt_left`)!
    d_tmp = expand_and_calibrate_bundle_jt(
        spk, vd_path, b_base, orig_keep, lm_npz, wav_npz, wav_B,
        clean_dense, clean_fe, train_n, extra_dense, extra_fe, set(), [],
        mw, dw, nw, son_p,
    )
    s2m_rules = parse_nonconflicting_s2m_rules(spk, d_tmp["keep"], d_tmp["cont"].astype(bool), d_tmp["cls"], labels, sacred_words)
    print(f"  [{spk}] Loaded {len(s2m_rules)} non-conflicting generalized .s2m rules!", flush=True)

    np.savez(out_cut / "golden/bundle.npz", **d_tmp)
    tmp_base_s215 = out_cut / "_tmp_base.s215"
    subprocess.run([str(PY), "s215_pack.py", "model", str(out_cut / "golden"), str(base_chain), str(out_dir / "props"), str(tmp_base_s215)],
                   cwd=str(ROOT / "reveng/s215"), stdout=subprocess.DEVNULL, check=True)

    # Step B: Pass 1 of `compile_targeted_and_s2m_trees` (discovers any `extra_list_triples` still missing from `cand`!)
    F_anc = clean_z(np.load(cache_dir / "F_anc_v2.npy"))
    F_anc_prose = F_anc[:180000]
    add2_stay, add2_unit, add2_entry, explicit_pairs, extra_list_triples, add2_pos_rows = compile_targeted_and_s2m_trees(
        spk, voice_dir, tmp_base_s215, cache_dir, F_anc_prose, s2m_rules, d_tmp["cont"].astype(bool), d_tmp["cls"], labels
    )

    # If Pass 1 discovered any `extra_list_triples` (e.g. `.s2m` units missing from 3.0.5's `list_units`!),
    # immediately un-prune them into `d_ship` and run Pass 2 so 100% of those slots compile into K-D boxes!
    if spk == "tom":
        # Un-prune whole-word singular EOS `street` (`news18_018` `51103..51112`, `ctx=['r','iy','pau','pau']`,
        # which had `prsl=[]` in 3.0.5 and won +3.01z on `by 26th Street.`!) + `driving2_079` `8684..8693`!
        st_phs = [labels.index(p) for p in ("s", "t", "r", "iy", "t")]
        pau_i = labels.index("pau")
        for seq_st in (list(range(51103, 51113)), list(range(8684, 8694))):
            for k_st in range(10):
                p_i = k_st // 2
                c_cl = st_phs[p_i] * 2 + (k_st & 1)
                r_i = st_phs[p_i + 1] if p_i + 1 < 5 else pau_i
                l_cands = [labels.index(lp) for lp in ("th", "t", "d", "n", "k", "pau") if lp in labels] if p_i == 0 else [st_phs[p_i - 1]]
                for l_i in l_cands:
                    extra_list_triples.append((l_i, c_cl, r_i, seq_st[k_st]))

        l_coda_cls = {labels.index(lp) * 2 + 1 for lp in ("th", "t", "d", "n", "k") if lp in labels}
        m_e0_b, m_s0_b, rms_e_b, rms_s_b = wav_B
        coda_us = np.array([u for u in range(len(d_tmp["cls"])) if d_tmp["keep"][u] and int(d_tmp["cls"][u]) in l_coda_cls], dtype=np.int32)
        le_c = m_e0_b[coda_us] - m_e0_b[coda_us].mean(axis=1, keepdims=True)
        for ru_st in (51103, 8684):
            rs_c = m_s0_b[ru_st] - m_s0_b[ru_st].mean()
            mj_c = np.sqrt(((le_c - rs_c) ** 2).mean(axis=1))
            dj_c = np.abs(rms_e_b[coda_us] - rms_s_b[ru_st])
            for u_l in coda_us[(dj_c <= 6.0) & (mj_c <= 1.85)].tolist():
                explicit_pairs.add((int(u_l), ru_st))
    else:
        # Smooth incoming `jt_left` pairs into CrysMara 2.1.5 `transmitted` (`301116`) & MID `Wisconsin` (`75460`)!
        m_e0_b, m_s0_b, rms_e_b, rms_s_b = wav_B
        for ru_cm, prev_phs in (
            (301116, ("z", "s", "n", "ng", "r", "l", "iy", "ix", "ax")),
            (75460, ("ix", "ax", "iy", "n", "m", "s", "z", "r", "l", "v")),
        ):
            l_cls_cm = {labels.index(lp) * 2 + 1 for lp in prev_phs if lp in labels}
            us_cm = np.array([u for u in range(len(d_tmp["cls"])) if d_tmp["keep"][u] and int(d_tmp["cls"][u]) in l_cls_cm], dtype=np.int32)
            le_cm = m_e0_b[us_cm] - m_e0_b[us_cm].mean(axis=1, keepdims=True)
            rs_cm = m_s0_b[ru_cm] - m_s0_b[ru_cm].mean()
            mj_cm = np.sqrt(((le_cm - rs_cm) ** 2).mean(axis=1))
            dj_cm = np.abs(rms_e_b[us_cm] - rms_s_b[ru_cm])
            for u_l in us_cm[(dj_cm <= 6.5) & (mj_cm <= 1.90)].tolist():
                explicit_pairs.add((int(u_l), ru_cm))

    d_ship = expand_and_calibrate_bundle_jt(
        spk, vd_path, b_base, orig_keep, lm_npz, wav_npz, wav_B,
        clean_dense, clean_fe, train_n, extra_dense, extra_fe, explicit_pairs, extra_list_triples,
        mw, dw, nw, son_p,
    )
    if extra_list_triples:
        np.savez(out_cut / "golden/bundle.npz", **d_ship)
        subprocess.run([str(PY), "s215_pack.py", "model", str(out_cut / "golden"), str(base_chain), str(out_dir / "props"), str(tmp_base_s215)],
                       cwd=str(ROOT / "reveng/s215"), stdout=subprocess.DEVNULL, check=True)
        add2_stay, add2_unit, add2_entry, explicit_pairs, _, add2_pos_rows = compile_targeted_and_s2m_trees(
            spk, voice_dir, tmp_base_s215, cache_dir, F_anc_prose, s2m_rules, d_ship["cont"].astype(bool), d_ship["cls"], labels
        )
    tmp_base_s215.unlink(missing_ok=True)

    # Step C: Compile `Bulk2` MTCUF trees (excluding sacred + Add2/S2M words/rows!)
    # `F_anc_bulk` already enforces exact row-level disjointness against `add2_pos_rows`,
    # so only exclude Sacred words here — preserving all Bulk2 multi-word forecast stretches!
    forbid_bulk = (sacred_words - {"tornado"}) | ({"transmitted", "wisconsin"} if spk == "donna" else set())
    keep_final = d_ship["keep"]
    raw_bulk_rows = pickle.loads((cache_dir / "verified_stretch_rows_v2.pkl").read_bytes())
    filtered_bulk = {}
    for (rkey, uid), val in raw_bulk_rows.items():
        if not keep_final[int(uid)]:
            continue
        parts = rkey.split(":")
        w_tokens = parts[2].split("_") if len(parts) > 2 else []
        if any(wt in forbid_bulk for wt in w_tokens):
            continue
        filtered_bulk[(rkey, int(uid))] = val
    F_anc_bulk = clean_z(np.vstack([F_anc, add2_pos_rows])) if len(add2_pos_rows) else F_anc
    bulk_stay, bulk_unit, bulk_entry = compile_verified_kd_trees(F_anc_bulk, filtered_bulk, u_wt=18.0, e_wt=12.0, s_wt=-7.0)

    # Step D: Cohesion + Run-Span + Pre-Pause / WSOLA-Lookahead Plural-Bleed Guard trees
    coh_stay = build_cohesion_stay_trees(labels, dz_mid, dz_it, dz_ie, dz_syl)
    run_unit = build_run_span_unit_trees(labels, u_med, u_long)
    pb_stay, pb_unit = build_plural_bleed_stop_guard(d_ship, labels, spk, vd_path)

    append_trees_to_model_txt(base_chain / "stay.txt", out_dir / "chain/stay.txt", add2_stay + bulk_stay + coh_stay + pb_stay)
    append_trees_to_model_txt(base_chain / "unit.txt", out_dir / "chain/unit.txt", add2_unit + bulk_unit + run_unit + pb_unit)
    append_trees_to_model_txt(base_chain / "entry.txt", out_dir / "chain/entry.txt", add2_entry + bulk_entry)
    append_trees_to_model_txt(base_chain / "pair.txt", out_dir / "chain/pair.txt", add2_entry + bulk_entry)

    w_dict = json.loads(str(b_base["weights"]))
    w_dict.update({"bL": bL, "jtb": jtb, "wJ": wJ, "jtc": jtc, "wF": wF, "wFree": wFree, "wLow": wLow})
    w_json = json.dumps(w_dict, sort_keys=True)

    # Step E: 0-ULP C parity check (`spfy_s215_check`)!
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

    # Step F: Pack shipping `.s215`!
    d_ship["v2_flags"] = np.int64(15)
    d_ship["weights"] = np.array(w_json)
    np.savez(out_cut / "golden/bundle.npz", **d_ship)
    subprocess.run([str(PY), "s215_pack.py", "model", str(out_cut / "golden"), str(out_dir / "chain"), str(out_dir / "props"), str(out_s215)],
                   cwd=str(ROOT / "reveng/s215"), check=True)


if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "both"
    if which in ("tom", "both"):
        build_smooth5_voice("tom")
    if which in ("donna", "both"):
        build_smooth5_voice("donna")
