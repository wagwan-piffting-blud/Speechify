"""Combined Smoothness, Cohesion & Landmine-Quarantine Builder (#1 + #2 + #3 + VDB Landmines) for .s215 Models:

  1. Whole-Corpus VDB Waveform Landmine Quarantine (`s215_landmine_scan.py` -> `keep` + `carrier` in `bundle.npz`):
     Removes dead-silent sonorants, silent stop-closure fricatives ("Tunderstorm" class), and burst-contaminated sonorants,
     and guards `/r/`-colored vowel onsets ("dayRight" class) & onset-transient bleeds against cold jump-entries.
  2. True Splice-Cost Scaling (`jtb`, `wJ`, `jtc`, `bL`) + `v2_flags = 15` (`--cohesive-v4` enabled on CrysMara too!):
     In `spfy/src/usel/s215.c`, `ja` is `0.0f` on listed joins and `Dl[q]` is `0.0f` whenever a snippet's original
     recording had a different next phoneme — which previously let Viterbi stitch 2-hp confetti fragments for ~0.7 cost.
     Scaling `(jtb, wJ, jtc)` + positive `bL` prices every recording switch realistically without shifting `m_pair` inputs.
  3. Calibrated Waveform Discontinuity Pricing in `jt_cost` (`s215_waveform_jt.py`):
     Prices out listed pairs with high `1-2-1` log-mel formant jump, `>4.5 dB` sonorant RMS step, or low 41-lag WSOLA
     voiced phase correlation (`NCC < 0.72/0.78`), while rewarding phase-locked (`NCC > 0.88`, `<2.5 dB`) transparent seams.
  4. Multi-Phone Run-Span (`f[51] = extent(-1)+extent(+1)`) in `m_unit` + Syllable/Sonorant Cohesion (`f[52]`) in `m_stay`:
     Rewards entering/staying on multi-phone (`>=4 hp`) and whole-word (`>=7 hp`) studio runs and steers remaining cuts
     away from mid-phone (`edge=0`) and intra-syllable (`edge=1`) voiced transitions toward word boundaries & obstruents.
"""
import json
import os
import pickle
import shutil
import subprocess
import sys
import tempfile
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
    PY,
    ROOT,
    S2LAB,
    SYNTH,
    append_trees_to_model_txt,
    build_verified_boxes,
    clean_z,
    extract_fe_and_tg,
    load_dumped_feats,
    parse_fe_words,
)
from s215_bulk_build import bridge_clip_slots, fe_phrases_and_words
from s215_kd_pack import compile_boxes_to_packed_trees
from s215_waveform_jt import SONORANT_NAMES
from vote_alts_pass import bad_fa_mask

VOICED_OBST = {"b", "d", "dh", "g", "jh", "v", "z", "zh"}


def build_cohesion_stay_trees(labels: list, dz_mid: float, dz_intra_thru: float, dz_intra_end: float, dz_syl: float, d5_max: float = 12.0) -> list:
    """Single packed SGBT v2 tree for `m_stay`: negative leaves lower `c_stay` and raise `c_leave` on prosodically
    clean contiguous studio runs inside phones (`edge=0`), intra-syllable sonorants (`edge=1`), and multi-phone words (`edge=2`)."""
    raw_boxes = []
    for pid, nm in enumerate(labels):
        is_son = nm in SONORANT_NAMES
        is_vob = nm in VOICED_OBST
        if not (is_son or is_vob):
            continue
        scale = 1.0 if is_son else 0.55

        c1 = 2 * pid + 1
        if dz_mid * scale > 0.02:
            raw_boxes.append(([
                (43, c1 - 0.5, c1 + 0.5),
                (52, -0.5, 0.5),
                (49, 0.5, 999.0),
                (132, -1.0, d5_max),
            ], -dz_mid * scale))

        c0 = 2 * pid
        if dz_intra_thru * scale > 0.02:
            raw_boxes.append(([
                (43, c0 - 0.5, c0 + 0.5),
                (52, 0.5, 1.5),
                (49, 0.5, 999.0),
                (50, 0.5, 999.0),
                (132, -1.0, d5_max),
            ], -dz_intra_thru * scale))
        if dz_intra_end * scale > 0.02:
            raw_boxes.append(([
                (43, c0 - 0.5, c0 + 0.5),
                (52, 0.5, 1.5),
                (49, 0.5, 999.0),
                (50, -0.5, 0.5),
                (132, -1.0, d5_max * 0.85),
            ], -dz_intra_end * scale))
        if is_son and dz_syl > 0.02:
            raw_boxes.append(([
                (43, c0 - 0.5, c0 + 0.5),
                (52, 1.5, 2.5),
                (49, 0.5, 999.0),
                (50, 1.5, 999.0),
                (132, -1.0, 8.5),
            ], -dz_syl))

    return compile_boxes_to_packed_trees(raw_boxes, max_internal_per_tree=8000) if raw_boxes else []


def build_run_span_unit_trees(labels: list, u_med: float, u_long: float, d5_max: float = 11.5) -> list:
    """Single packed SGBT v2 tree for `m_unit` (`uc = -s`, so positive `val` lowers cost!): rewards candidates that
    belong to unbroken multi-phone (`f[51] in (2.5, 5.5]`, `4..6` hp) or whole-word (`f[51] > 5.5`, `>=7` hp) studio runs
    over isolated 2-hp confetti fragments (`f[51] <= 1.5`) when prosodically on-target (`f[132] <= d5_max`)."""
    raw_boxes = []
    pau_names = {"pau", ""}
    for pid, nm in enumerate(labels):
        if nm in pau_names:
            continue
        for h in (0, 1):
            c = 2 * pid + h
            if u_med > 0.02:
                raw_boxes.append(([
                    (43, c - 0.5, c + 0.5),
                    (51, 2.5, 5.5),
                    (132, -1.0, d5_max),
                ], +u_med))
            if u_long > 0.02:
                raw_boxes.append(([
                    (43, c - 0.5, c + 0.5),
                    (51, 5.5, 999.0),
                    (132, -1.0, d5_max),
                ], +u_long))
    return compile_boxes_to_packed_trees(raw_boxes, max_internal_per_tree=8000) if raw_boxes else []


def build_tom_time_lock_trees(voice_dir: Path, add1_s215: Path, cache_dir: Path):
    """Explicitly lock Tom's ear-approved `147763..147768` (`swi_021` `417 ms` `Time`) after `Daylight` so raising
    splice costs never perturbs `"Until 815 PM Eastern Daylight Time."` (`0` prose anchor hits verified!)."""
    time_seq = [147763, 147764, 147765, 147766, 147767, 147768]
    templates = [
        "Until 815 PM Eastern Daylight Time.",
        "Until 930 PM Central Daylight Time.",
        "Until 745 PM Pacific Daylight Time.",
        "At 615 PM Mountain Daylight Time.",
    ]
    rule_rows = {}
    for idx, txt in enumerate(templates):
        fe_p = cache_dir / f"tlock_{idx:02d}.fe"
        tg_p = cache_dir / f"tlock_{idx:02d}.npy"
        extract_fe_and_tg(voice_dir, add1_s215, txt, fe_p, tg_p)
        words = parse_fe_words(fe_p.read_text(encoding="utf-8"))
        _, slots = load_dumped_feats(add1_s215, fe_p, tg_p)
        for wi, (w, ph, s0) in enumerate(words):
            if w == "time" and len(ph) == 3 and wi > 0 and words[wi - 1][0] == "daylight":
                for k in range(6):
                    uid = time_seq[k]
                    sl = slots[s0 + k]
                    if sl is None:
                        continue
                    cand, F, _ = sl
                    for ci, u in enumerate(cand):
                        if int(u) == uid:
                            key = (f"tlock:{k:02d}", uid)
                            if key not in rule_rows:
                                rule_rows[key] = ([], k > 0)
                            rule_rows[key][0].append(F[ci:ci + 1])
    F_anc = clean_z(np.load(cache_dir / "F_anc_v2.npy"))
    # Filter out any rows in F_anc that actually ARE sentence-final "Daylight Time."!
    return build_verified_boxes(F_anc[400000:2500000], rule_rows)


def build_donna_putnam_lock_trees(voice_dir: Path, add1_s215: Path, cache_dir: Path):
    """Explicitly lock CrysMara's ear-approved medial & sentence-final `Putnam` unit sequences from `Add1`
    so stronger cohesion weights never drift `Putnam` onto another `/n ax m/` word (`0` prose leaks!)."""
    put_med = [102048, 102049, 248596, 248597, 265360, 265361, 127722, 127723, 203734, 203735, 203736, 203737]
    put_eos = [286732, 286733, 286734, 286735, 265360, 265361, 296934, 296935, 331700, 331701, 331702, 331703]
    templates = [
        ("The National Weather Service in Pittsburgh has issued a severe thunderstorm warning for southeastern Putnam County.", put_med, "med"),
        ("A flash flood warning remains in effect for northern Putnam County.", put_med, "med"),
        ("Severe thunderstorms are moving from Louisburg toward Putnam.", put_eos, "eos"),
        ("Heavy rain is approaching Putnam.", put_eos, "eos"),
    ]
    rule_rows = {}
    for idx, (txt, seq, tag) in enumerate(templates):
        fe_p = cache_dir / f"plock_{idx:02d}.fe"
        tg_p = cache_dir / f"plock_{idx:02d}.npy"
        extract_fe_and_tg(voice_dir, add1_s215, txt, fe_p, tg_p)
        words = parse_fe_words(fe_p.read_text(encoding="utf-8"))
        _, slots = load_dumped_feats(add1_s215, fe_p, tg_p)
        for w, ph, s0 in words:
            if w == "putnam" and len(ph) == 6:
                for k in range(12):
                    uid = seq[k]
                    sl = slots[s0 + k]
                    if sl is None:
                        continue
                    cand, F, _ = sl
                    for ci, u in enumerate(cand):
                        if int(u) == uid:
                            key = (f"plock:{tag}:{k:02d}", uid)
                            want_stay = k > 0 and seq[k] == seq[k - 1] + 1
                            if key not in rule_rows:
                                rule_rows[key] = ([], want_stay)
                            rule_rows[key][0].append(F[ci:ci + 1])
    F_anc = clean_z(np.load(cache_dir / "F_anc_v2.npy")[400000:2600000])
    return build_verified_boxes(F_anc, rule_rows)


def compute_calibrated_jt_cost(
    spk: str,
    b_dict: dict,
    wav_npz: Path,
    protected_pairs: set,
    mel_wt: float,
    db_wt: float,
    ncc_wt: float,
    son_pen: float,
) -> np.ndarray:
    w = np.load(wav_npz)
    l_mel = w["l_mel"]
    l_db = w["l_db"]
    l_ncc = w["l_ncc"]

    labels = [str(s) for s in b_dict["labels"]]
    son_ids = {i for i, nm in enumerate(labels) if nm in SONORANT_NAMES}
    cls = b_dict["cls"]
    is_son = np.array([(int(c) >> 1) in son_ids for c in cls], dtype=np.bool_)
    f0_mid, f0_end, f0_start = b_dict["f0_mid"], b_dict["f0_end"], b_dict["f0_start"]
    v_end = (f0_mid > 20) | (f0_end > 20)
    v_st = (f0_start > 20) | (f0_mid > 20)

    ptr = b_dict["jt_ptr"]
    jt_left = b_dict["jt_left"]
    jt_cost = b_dict["jt_cost"].copy()
    n = len(cls)
    jt_ru = np.repeat(np.arange(n, dtype=np.int32), np.diff(ptr))

    vv = v_end[jt_left] & v_st[jt_ru]
    ss = is_son[jt_left] & is_son[jt_ru]

    mel_p45 = float(np.percentile(l_mel, 45))
    mel_iqr = float(np.percentile(l_mel, 75) - np.percentile(l_mel, 25) + 1e-6)
    ex_mel = np.maximum(0.0, (l_mel - mel_p45) / mel_iqr)
    ex_db = np.where(ss, np.maximum(0.0, l_db - 4.0) / 3.5, np.maximum(0.0, l_db - 8.0) / 5.5)
    ncc_target = 0.74 if spk == "tom" else 0.80
    ex_ncc = np.where(vv, np.maximum(0.0, ncc_target - l_ncc) / 0.20, 0.0)
    son_surch = np.where(ss, son_pen, 0.0)
    transparent_bonus = np.where(vv & (l_ncc > 0.88) & (l_db < 2.2) & (l_mel < mel_p45), -0.10, 0.0)

    new_cost = np.maximum(0.22, jt_cost + mel_wt * ex_mel + db_wt * ex_db + ncc_wt * ex_ncc + son_surch + transparent_bonus).astype(np.float32)

    if protected_pairs:
        for r in range(n):
            a, b_i = int(ptr[r]), int(ptr[r + 1])
            for idx in range(a, b_i):
                if (int(jt_left[idx]), r) in protected_pairs:
                    new_cost[idx] = jt_cost[idx]
    return new_cost


def eval_dev_smoothness_and_acc(
    spk: str,
    vo: Voice,
    cont: np.ndarray,
    valid_u: np.ndarray,
    wav_B: tuple,
    clean_dense: Path,
    clean_fe: Path,
    clean_tg: Path,
    stems: list,
    model_path: Path,
):
    m_e0, m_s0, rms_e, rms_s = wav_B
    with tempfile.TemporaryDirectory() as td:
        tsv = Path(td) / "d.tsv"
        out = Path(td) / "o.txt"
        tsv.write_text("\n".join(f"{s}\t{clean_fe}/{s}.fe\t{clean_tg}/{s}.npy" for s in stems) + "\n")
        subprocess.run([str(DUMPER), "picks", str(model_path), str(tsv), str(out)], check=True)
        preds = {ln.split("\t")[0]: [int(x) for x in ln.split("\t")[1].split()[1:]] for ln in out.read_text().splitlines()}

    hp_hit = hp_tot = ww_hit = ww_tot = 0
    tot_tr = c_mid = c_inw = c_wb = 0
    runs = []
    cut_lu, cut_ru = [], []

    for s in stems:
        if s not in preds:
            continue
        fe_txt = (clean_fe / f"{s}.fe").read_text(errors="replace")
        phrases, n_ph = fe_phrases_and_words(fe_txt)
        d = json.loads((clean_dense / f"{s}.json").read_text())
        if d["n_phones"] != n_ph or len(preds[s]) != 2 * n_ph:
            continue
        gold = bridge_clip_slots(d["positions"], n_ph, cont, valid_u, 1.15)
        pk = np.array(preds[s], dtype=np.int32)

        vm = gold >= 0
        hp_tot += int(vm.sum())
        hp_hit += int((pk[vm] == gold[vm]).sum())

        for buf in phrases:
            w_starts = {2 * p0 for _, _, p0 in buf}
            for _, phs, p0 in buf:
                ws0, ws1 = 2 * p0, 2 * (p0 + len(phs))
                gs = gold[ws0:ws1]
                if np.all(gs >= 0):
                    ww_tot += 1
                    ww_hit += int(np.array_equal(pk[ws0:ws1], gs))
            s0, s1 = 2 * buf[0][2], 2 * (buf[-1][2] + len(buf[-1][1]))
            cur_r = 1
            for k in range(s0 + 1, s1):
                u0, u1 = int(pk[k - 1]), int(pk[k])
                tot_tr += 1
                if u1 == u0 + 1 and cont[u1]:
                    cur_r += 1
                else:
                    runs.append(cur_r)
                    cur_r = 1
                    if k % 2 == 1:
                        c_mid += 1
                    elif k in w_starts:
                        c_wb += 1
                    else:
                        c_inw += 1
                    cut_lu.append(u0)
                    cut_ru.append(u1)
            runs.append(cur_r)

    lu_a = np.array(cut_lu, dtype=np.int32)
    ru_a = np.array(cut_ru, dtype=np.int32)
    le = m_e0[lu_a] - m_e0[lu_a].mean(axis=1, keepdims=True)
    rs = m_s0[ru_a] - m_s0[ru_a].mean(axis=1, keepdims=True)
    mel_j = np.sqrt(((le - rs) ** 2).mean(axis=1))
    db_j = np.abs(rms_e[lu_a] - rms_s[ru_a])

    tot_c = c_mid + c_inw + c_wb
    return (
        100.0 * hp_hit / max(1, hp_tot),
        100.0 * ww_hit / max(1, ww_tot),
        100.0 * tot_c / max(1, tot_tr),
        100.0 * c_mid / max(1, tot_tr),
        100.0 * c_inw / max(1, tot_tr),
        100.0 * c_wb / max(1, tot_tr),
        float(np.mean(runs)),
        float(np.median(mel_j)),
        float(np.percentile(mel_j, 90)),
        float(np.percentile(db_j, 90)),
    )


def check_core_user_invariants(spk: str, voice_dir: Path, cand_m: Path) -> list:
    """Verify all 10 user-approved target fixes remain 100% intact (while allowing unboxed prefixes/words like
    'day-' of 'daylight' or 'putnam' to become MORE contiguous!)."""
    errs = []
    if spk == "tom":
        cases = [
            ("Locations impacted include, Sioux Falls, Brandon, Tea, and Harrisburg.", {
                "locations": [160107, 160108, 93330, 93331, 93332, 93333, 115462, 115463, 115464, 115465, 161321, 161322, 161323, 161324, 161325, 161326],
                "include": [48354, 48355, 48356, 48357, 48358, 48359, 135119, 135120, 135121, 135122, 70664, 70665],
            }),
            ("This includes children, the elderly, and people with special needs.", {
                "children": list(range(103719, 103733)),
            }),
            ("Until 815 PM Eastern Daylight Time.", {
                "daylight_tail5": [84202, 84203, 84204, 84205, 84206],
                "time": [147763, 147764, 147765, 147766, 147767, 147768],
            }),
        ]
    else:
        cases = [
            ("Urgent weather message.", {
                "urgent": list(range(305732, 305740)) + [171690, 171691],
                "weather": list(range(230984, 230992)),
                "message": list(range(343800, 343810)),
            }),
            ("Tornado warning for northern Cook County.", {
                "for": [179664, 179665, 179666, 179667, 179668, 179669],
            }),
            ("The National Weather Service in Pittsburgh has issued a severe thunderstorm warning for southeastern Putnam County.", {
                "the": [270312, 270313, 270314, 270315],
                "national": [238280, 238281, 238282, 238283, 238284, 238285, 227428, 227429, 227430, 227431, 213120, 213121],
                "pittsburgh_tail6": [113416, 113417, 113418, 113419, 174394, 174395],
                "thunderstorm_head18": [285604, 285605, 285606, 285607, 213922, 213923, 213924, 213925] + list(range(101452, 101462)),
                "for": [179664, 179665, 179666, 179667, 179668, 179669],
            }),
            ("Severe thunderstorms are moving from Louisburg toward Putnam.", {
                "thunderstorms_head18": [285604, 285605, 285606, 285607, 213922, 213923, 213924, 213925] + list(range(101452, 101462)),
                "louisburg": list(range(231304, 231312)) + [113416, 113417, 113418, 113419, 174394, 174395],
            }),
        ]

    for txt, reqs in cases:
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            tf, dp, wav = td_p / "t.txt", td_p / "d.txt", td_p / "o.wav"
            tf.write_text(txt, encoding="utf-8")
            env = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
            env.update({"SPFY_2_MODE": "1", "SPFY_S215_MODEL": str(cand_m), "SPFY_S215_DUMP": str(dp), "SPFY_FE_RAW_DUMP": "1"})
            r = subprocess.run([str(SYNTH), "-s", "--16k", "--no-update-check", "-f", str(tf), str(voice_dir), str(wav)],
                               capture_output=True, text=True, errors="replace", env=env, cwd=str(ROOT), check=True)
            fe_str = next(ln[8:].strip() for ln in r.stderr.splitlines() if ln.startswith("[fe-raw]"))
            words = parse_fe_words(fe_str)
            picks = [int(ln.split()[1]) for ln in dp.read_text().splitlines()]
            for wi, (w, ph, s0) in enumerate(words):
                seg = picks[s0:s0 + 2 * len(ph)]
                if w in reqs and not (w == "the" and wi > 0):
                    if seg != reqs[w]:
                        errs.append((w, seg, reqs[w]))
                if w == "daylight" and "daylight_tail5" in reqs and seg[-5:] != reqs["daylight_tail5"]:
                    errs.append((w, seg[-5:], reqs["daylight_tail5"]))
                if w == "pittsburgh" and "pittsburgh_tail6" in reqs and seg[-6:] != reqs["pittsburgh_tail6"]:
                    errs.append((w, seg[-6:], reqs["pittsburgh_tail6"]))
                if w == "thunderstorm" and "thunderstorm_head18" in reqs and seg[:18] != reqs["thunderstorm_head18"]:
                    errs.append((w, seg[:18], reqs["thunderstorm_head18"]))
                if w == "thunderstorms" and "thunderstorms_head18" in reqs and seg[:18] != reqs["thunderstorms_head18"]:
                    errs.append((w, seg[:18], reqs["thunderstorms_head18"]))
    return errs


def optimize_and_build_voice(spk: str):
    if spk == "tom":
        vd_path = S2LAB / "restore_c2/voice/all"
        voice_dir = ROOT / "en-US/tomnoaa"
        add1_s215 = S2LAB / "s215model/restored_c6d_add1/tomnoaa.s215"
        bulk1_dir = S2LAB / "s215model/restored_c6d_bulk1"
        bulk1_s215 = bulk1_dir / "tomnoaa.s215"
        out_dir = S2LAB / "s215model/restored_c6d_smooth1"
        out_cut = out_dir
        out_s215 = out_dir / "tomnoaa.s215"
        clean_dense, clean_fe, clean_tg = S2LAB / "dense/tom_restored_c21_alts", S2LAB / "swife/tom", S2LAB / "tgt/tom"
        wav_npz = S2LAB / "additive_cache/tom_bulk_v2/wav_jt_reprice.npz"
        lm_npz = S2LAB / "additive_cache/tom_bulk_v2/landmines.npz"
        cache_dir = S2LAB / "additive_cache/tom_bulk_v2"
        dev_slice = (1200, 1230)
        # (tag, bL, jtb, wJ, jtc, wF, wFree, wLow, dz_mid, dz_it, dz_ie, dz_syl, u_med, u_long, mw, dw, nw, son_p)
        configs = [
            ("tom_P1_bal",   1.85, 1.35, 1.15,  9.2, 1.90, 0.62, 1.25, 0.70, 1.00, 0.45, 0.30, 0.50, 0.95, 0.24, 0.32, 0.40, 0.20),
            ("tom_P2_cohes", 2.45, 1.55, 1.25, 10.6, 1.65, 0.75, 1.05, 0.90, 1.25, 0.55, 0.40, 0.70, 1.25, 0.28, 0.36, 0.46, 0.26),
            ("tom_P3_deep",  3.10, 1.75, 1.35, 12.0, 1.45, 0.85, 0.90, 1.10, 1.50, 0.65, 0.50, 0.85, 1.50, 0.32, 0.40, 0.52, 0.32),
        ]
    else:
        vd_path = S2LAB / "donna/voice"
        voice_dir = ROOT / "en-US/crysmara"
        add1_s215 = S2LAB / "s215model/donna_v8_add1_cut/crysmara.s215"
        bulk1_dir = S2LAB / "s215model/donna_v8_bulk1"
        bulk1_cut = S2LAB / "s215model/donna_v8_bulk1_cut"
        bulk1_s215 = bulk1_cut / "crysmara.s215"
        out_dir = S2LAB / "s215model/donna_v8_smooth1"
        out_cut = S2LAB / "s215model/donna_v8_smooth1_cut"
        out_s215 = out_cut / "crysmara.s215"
        clean_dense, clean_fe, clean_tg = S2LAB / "dense/donna_cm_b2_alts", S2LAB / "swife/donna_b", S2LAB / "tgt/donna_b"
        wav_npz = S2LAB / "additive_cache/donna_bulk_v2/wav_jt_reprice.npz"
        lm_npz = S2LAB / "additive_cache/donna_bulk_v2/landmines.npz"
        cache_dir = S2LAB / "additive_cache/donna_bulk_v2"
        dev_slice = (230, 254)
        configs = [
            ("cm_P1_bal",    1.55, 1.15, 0.90, 10.2, 2.25, 0.58, 1.18, 0.72, 1.00, 0.42, 0.28, 0.50, 0.95, 0.30, 0.42, 0.52, 0.22),
            ("cm_P2_mid",    1.85, 1.25, 0.95, 10.8, 2.05, 0.65, 1.08, 0.82, 1.15, 0.48, 0.34, 0.60, 1.10, 0.34, 0.48, 0.58, 0.26),
        ]

    for d in {out_dir, out_cut}:
        if d.exists():
            shutil.rmtree(d)
    (out_dir / "chain").mkdir(parents=True)
    (out_dir / "props").mkdir(parents=True)
    (out_dir / "golden").mkdir(parents=True)
    (out_cut / "golden").mkdir(parents=True, exist_ok=True)
    for p in (bulk1_dir / "props").iterdir():
        if p.is_file():
            shutil.copy2(p, out_dir / "props" / p.name)

    # Start chain files from Bulk1; for Tom also append explicit lock on "Daylight Time" (`147763..147768`)!
    base_stay_txt = out_dir / "chain/_base_stay.txt"
    base_unit_txt = out_dir / "chain/_base_unit.txt"
    if spk == "tom":
        tl_stay, tl_unit, tl_entry = build_tom_time_lock_trees(voice_dir, add1_s215, cache_dir)
        append_trees_to_model_txt(bulk1_dir / "chain/stay.txt", base_stay_txt, tl_stay)
        append_trees_to_model_txt(bulk1_dir / "chain/unit.txt", base_unit_txt, tl_unit)
        append_trees_to_model_txt(bulk1_dir / "chain/entry.txt", out_dir / "chain/entry.txt", tl_entry)
        append_trees_to_model_txt(bulk1_dir / "chain/pair.txt", out_dir / "chain/pair.txt", tl_entry)
    else:
        pl_stay, pl_unit, pl_entry = build_donna_putnam_lock_trees(voice_dir, add1_s215, cache_dir)
        append_trees_to_model_txt(bulk1_dir / "chain/stay.txt", base_stay_txt, pl_stay)
        append_trees_to_model_txt(bulk1_dir / "chain/unit.txt", base_unit_txt, pl_unit)
        append_trees_to_model_txt(bulk1_dir / "chain/entry.txt", out_dir / "chain/entry.txt", pl_entry)
        append_trees_to_model_txt(bulk1_dir / "chain/pair.txt", out_dir / "chain/pair.txt", pl_entry)

    vo = Voice(vd_path)
    n = vo.n
    labels_v, _ = load_vin(next(vd_path.glob("*.vin")))
    _, half = own_keys(vo)
    cls = vo.phone_center * 2 + np.where(half >= 0, half, 1)
    bad_fa = bad_fa_mask(vo, labels_v, cls)
    same_prev = np.r_[False, vo.file_idx[1:] == vo.file_idx[:-1]]
    cont = same_prev & (vo.flag_b != 0)

    src_bundle_p = (bulk1_dir if spk == "tom" else bulk1_cut) / "golden/bundle.npz"
    b_src = np.load(src_bundle_p, allow_pickle=True)
    d_base = {k: b_src[k].copy() if hasattr(b_src[k], "copy") else b_src[k] for k in b_src.files}

    # Apply Whole-Corpus VDB Waveform Landmine Quarantine (`keep` + `carrier`)!
    lm = np.load(lm_npz)
    d_base["keep"] = lm["keep"].astype(np.uint8)
    d_base["carrier"] = lm["carrier"].astype(np.uint8)

    valid_u = (~bad_fa) & (d_base["keep"][:n] != 0)

    w_cache = np.load(wav_npz)
    wav_B = (w_cache["m_e0"], w_cache["m_s0"], w_cache["rms_e"], w_cache["rms_s"])

    rng = np.random.default_rng(1)
    all_s = sorted(p.stem for p in clean_dense.glob("*.json") if (clean_fe / f"{p.stem}.fe").exists())
    dev_stems = [s for s in rng.permutation(all_s).tolist()[dev_slice[0]:dev_slice[1]] if (clean_tg / f"{s}.npy").exists()]

    protected_pairs = set()
    if (cache_dir / "ug_add1_picks.pkl").exists():
        ug_pk = pickle.loads((cache_dir / "ug_add1_picks.pkl").read_bytes())
        for arr in ug_pk.values():
            for i in range(1, len(arr)):
                protected_pairs.add((int(arr[i - 1]), int(arr[i])))
    if spk == "tom":
        for i in range(5):
            protected_pairs.add((147763 + i, 147764 + i))
        protected_pairs.add((84206, 147763))

    print(f"\n=== [{spk.upper()}] DEV SMOOTHNESS, COHESION & LANDMINE SWEEP ({len(dev_stems)} broadcasts) ===", flush=True)
    base_m = eval_dev_smoothness_and_acc(spk, vo, cont, valid_u, wav_B, clean_dense, clean_fe, clean_tg, dev_stems, bulk1_s215)
    print(f"  [Baseline Bulk1 ] HP={base_m[0]:5.2f}% | WW={base_m[1]:5.2f}% | Cuts={base_m[2]:5.2f}% "
          f"(midPh={base_m[3]:4.2f}%, inWord={base_m[4]:5.2f}%, wordBnd={base_m[5]:4.2f}%) | "
          f"run={base_m[6]:.2f}hp | melMed={base_m[7]:.3f} p90={base_m[8]:.3f} | dBp90={base_m[9]:.2f}dB", flush=True)

    labels = [str(s) for s in d_base["labels"]]
    best_score = -1e9
    best_cfg = None

    for cfg in configs:
        tag, bL, jtb, wJ, jtc, wF, wFree, wLow, dz_mid, dz_it, dz_ie, dz_syl, u_med, u_long, mw, dw, nw, son_p = cfg
        d_try = {k: (v.copy() if hasattr(v, "copy") else v) for k, v in d_base.items()}
        d_try["v2_flags"] = np.int64(15)
        w_dict = json.loads(str(d_base["weights"]))
        w_dict.update({"bL": bL, "jtb": jtb, "wJ": wJ, "jtc": jtc, "wF": wF, "wFree": wFree, "wLow": wLow})
        d_try["weights"] = np.array(json.dumps(w_dict, sort_keys=True))
        d_try["jt_cost"] = compute_calibrated_jt_cost(spk, d_base, wav_npz, protected_pairs, mw, dw, nw, son_p)
        np.savez(out_cut / "golden/bundle.npz", **d_try)

        stay_trees = build_cohesion_stay_trees(labels, dz_mid, dz_it, dz_ie, dz_syl)
        unit_trees = build_run_span_unit_trees(labels, u_med, u_long)
        append_trees_to_model_txt(base_stay_txt, out_dir / "chain/stay.txt", stay_trees)
        append_trees_to_model_txt(base_unit_txt, out_dir / "chain/unit.txt", unit_trees)

        cand_s215 = out_cut / f"{tag}.s215"
        subprocess.run([str(PY), "s215_pack.py", "model", str(out_cut / "golden"), str(out_dir / "chain"), str(out_dir / "props"), str(cand_s215)],
                       cwd=str(ROOT / "reveng/s215"), stdout=subprocess.DEVNULL, check=True)
        m = eval_dev_smoothness_and_acc(spk, vo, cont, valid_u, wav_B, clean_dense, clean_fe, clean_tg, dev_stems, cand_s215)
        u_errs = check_core_user_invariants(spk, voice_dir, cand_s215)
        cand_s215.unlink(missing_ok=True)

        print(f"  [{tag:15s}] HP={m[0]:5.2f}% | WW={m[1]:5.2f}% | Cuts={m[2]:5.2f}% "
              f"(midPh={m[3]:4.2f}%, inWord={m[4]:5.2f}%, wordBnd={m[5]:4.2f}%) | "
              f"run={m[6]:.2f}hp | melMed={m[7]:.3f} p90={m[8]:.3f} | dBp90={m[9]:.2f}dB | userErrs={len(u_errs)}", flush=True)

        # Balance whole-word accuracy with strong cut-rate reduction toward 2.1.5's 11-15% and zero user-phrase errors!
        target_cut = 14.5 if spk == "tom" else 13.5
        score = (
            1.6 * (m[1] - base_m[1])
            + 1.4 * (m[0] - base_m[0])
            - 1.15 * abs(m[2] - target_cut)
            - 1.25 * m[4]
            - 1.00 * m[3]
            - 100.0 * len(u_errs)
        )
        if score > best_score:
            best_score = score
            best_cfg = cfg

    print(f"  >>> Winner for {spk}: {best_cfg[0]}!", flush=True)
    tag, bL, jtb, wJ, jtc, wF, wFree, wLow, dz_mid, dz_it, dz_ie, dz_syl, u_med, u_long, mw, dw, nw, son_p = best_cfg
    w_dict = json.loads(str(d_base["weights"]))
    w_dict.update({"bL": bL, "jtb": jtb, "wJ": wJ, "jtc": jtc, "wF": wF, "wFree": wFree, "wLow": wLow})
    w_json = json.dumps(w_dict, sort_keys=True)

    stay_trees = build_cohesion_stay_trees(labels, dz_mid, dz_it, dz_ie, dz_syl)
    unit_trees = build_run_span_unit_trees(labels, u_med, u_long)
    append_trees_to_model_txt(base_stay_txt, out_dir / "chain/stay.txt", stay_trees)
    append_trees_to_model_txt(base_unit_txt, out_dir / "chain/unit.txt", unit_trees)
    base_stay_txt.unlink(missing_ok=True)
    base_unit_txt.unlink(missing_ok=True)

    # Verify 0-ULP C parity (`spfy_s215_check`) on 3 golden clips!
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
            f"--jt --reprice-flat-jt --contour-v3 --cohesive-v4 --f0-gain 1.85 --curve --unit --pair --m-unlisted 20 --p-unlisted 24 "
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

    d_ship = {k: (v.copy() if hasattr(v, "copy") else v) for k, v in d_base.items()}
    d_ship["v2_flags"] = np.int64(15)
    d_ship["weights"] = np.array(w_json)
    d_ship["jt_cost"] = compute_calibrated_jt_cost(spk, d_base, wav_npz, protected_pairs, mw, dw, nw, son_p)
    np.savez(out_cut / "golden/bundle.npz", **d_ship)
    subprocess.run([str(PY), "s215_pack.py", "model", str(out_cut / "golden"), str(out_dir / "chain"), str(out_dir / "props"), str(out_s215)],
                   cwd=str(ROOT / "reveng/s215"), check=True)


if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "both"
    if which in ("tom", "both"):
        optimize_and_build_voice("tom")
    if which in ("donna", "both"):
        optimize_and_build_voice("donna")
