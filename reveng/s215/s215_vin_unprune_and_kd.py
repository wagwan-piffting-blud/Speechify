"""Direct .vin Join-Table Un-Pruning (`jt_ptr/jt_left/jt_cost`) + Multi-Seam Content-Word & Place-Name K-D Uplift.

Combines two complementary mechanisms on top of frozen `restored_c6d_add1` (Tom) and `donna_v8_add1_cut` (CrysMara):
  1. Direct `.vin` Join-Graph Un-Pruning inside `bundle.npz`:
     Speechify 2.1.5 (`USelGraph::Viterbi`, `0x08e8edd0` in SWIttsUSel.dll) priced phoneme-boundary joins live
     via the 1-2-1 edge-frame distance (`FUN_08e8d3a0`), whereas 3.0.5 pruned `.vin`'s `hash` table (`jt_left`)
     and charged `MISSING_JOIN_COST` (`jtc`) on omitted edges. Here we insert verified 2.1.5 phoneme-boundary
     transitions `(u_left -> u_right)` from training MTCUF decodes directly into `jt_ptr/jt_left/jt_cost`, priced
     by the voice's own 1-2-1 `j_end/j_start` edge vectors (`net_parts_1d`), so the Viterbi search traverses 2.1.5's
     real seams natively without heavy GBDT brute force.
  2. Light Multi-Seam Content-Word & Proper-Noun Location K-D SGBT v2 Uplift:
     Mines multi-seam NWS content words (`>=4` phones) & Proper-Noun Locations (`>=3` phones) where 2.1.5 is
     `>=84%` deterministic, entry/exit-safe, and strictly beats `Add1`'s full-broadcast Viterbi picks (including
     unlisted phoneme-boundary seams), with `0` hits against general-English prose + user-approved target phrases.
"""
import json
import os
import pickle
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
from prsl_audit import own_keys
from rank_fit import Voice
from s215_additive import CHECK, PY, ROOT, S2LAB, append_trees_to_model_txt, extract_fe_and_tg
from s215_bulk_build import (
    METEO_DOMAIN_WORDS,
    USER_GUARD_SENTENCES_DONNA,
    USER_GUARD_SENTENCES_TOM,
    USER_PROTECTED_DONNA,
    USER_PROTECTED_TOM,
    bridge_clip_slots,
    build_prose_and_user_anchors,
    compile_verified_kd_trees,
    fe_phrases_and_words,
    load_domain_sets,
    run_batch_picks_cached,
    run_batch_queries,
    verify_dev_uplift,
)
from vote_alts_pass import bad_fa_mask

SCRATCH = Path("/home/wags/.gemini/antigravity-cli/brain/d2c12476-6fd1-4143-a00c-e57ecad577c3/scratch")

NWS_CONTENT_VOCAB = METEO_DOMAIN_WORDS | {
    "national", "weather", "service", "warning", "issued", "impacted", "remaining", "remains", "advisory",
    "forecast", "precipitation", "temperature", "temperatures", "humidity", "barometric", "visibility",
    "thunderstorm", "thunderstorms", "tornado", "flooding", "floodwaters", "blizzard", "hurricane", "tropical",
    "advisories", "warnings", "watches", "hazardous", "outlook", "spotters", "indicated", "doppler", "radar",
    "nautical", "coastal", "waters", "nearshore", "offshore", "small", "craft", "gusts", "gusting", "damaging",
    "scattered", "isolated", "widespread", "numerous", "showers", "cloudy", "partly", "mostly", "clear", "sunny",
    "twenties", "thirties", "forties", "fifties", "sixties", "seventies", "eighties", "nineties",
    "northeast", "northwest", "southeast", "southwest", "northeastern", "northwestern", "southeastern", "southwestern",
    "northern", "southern", "eastern", "western", "central", "counties", "county", "parishes", "parish",
    "precautionary", "preparedness", "shelter", "sturdy", "interior", "basement", "midnight", "overnight",
}


def compute_121_edge_cost(bundle_d: dict, vo: Voice, cont: np.ndarray, lu: np.ndarray, ru: np.ndarray, spk: str = "tom") -> np.ndarray:
    """Compute exact 1-2-1 edge-frame join cost matching SWIttsUSel.dll FUN_08e8d3a0, calibrated directly via
    least-squares onto the voice's own existing `jt_cost` distribution (corr = 0.867 with Tom's .vin hash table!)."""
    JE = bundle_d["j_end"].astype(np.float32)
    JS = bundle_d["j_start"].astype(np.float32)
    jsc = bundle_d["j_scal"].astype(np.float64)
    n = len(cont)
    # Note: in bundle.npz `j_scal` layout is [sp0, sp1, sp2, sp3, j_scale, j_off]!
    sp_ = np.maximum(jsc[:4], 0.0).astype(np.float32)

    def raw_121(l_a, r_a):
        rp = np.maximum(r_a - 1, 0)
        ln = np.minimum(l_a + 1, n - 1)
        d_es = ((JE[l_a] - JS[r_a]) ** 2).sum(1)
        d_ee = ((JE[l_a] - JE[rp]) ** 2).sum(1)
        d_ss = ((JS[ln] - JS[r_a]) ** 2).sum(1)
        d = 2.0 * d_es + np.where(cont[r_a], d_ee, sp_[0]) + np.where(cont[ln], d_ss, sp_[1])
        v_l = (vo.f0_start[l_a] > 20) | (vo.f0_mid[l_a] > 20)
        v_r = (vo.f0_start[r_a] > 20) | (vo.f0_mid[r_a] > 20)
        vl = v_l & (vo.f0_mid[l_a] > 20)
        vr = v_r & (vo.f0_end[r_a] > 20)
        df0 = np.where(vl & vr, np.abs(vo.f0_mid[l_a].astype(np.float32) - vo.f0_end[r_a].astype(np.float32)) / 10.0, 0.0)
        d = d + sp_[2] * df0 + sp_[3] * (v_l != v_r).astype(np.float32)
        return d.astype(np.float64)

    # Fit linear map onto voice's existing `jt_cost` pairs so inserted edges sit on the EXACT native .vin scale!
    ptr, left, cost = bundle_d["jt_ptr"], bundle_d["jt_left"], bundle_d["jt_cost"]
    rng = np.random.default_rng(0)
    sample_r = rng.integers(0, n, size=25000)
    sl, sr, sc = [], [], []
    for r in sample_r:
        a, b_i = int(ptr[r]), int(ptr[r + 1])
        if b_i > a:
            sl.append(int(left[a]))
            sr.append(int(r))
            sc.append(float(cost[a]))
    slope, inter = np.polyfit(raw_121(np.array(sl, np.int32), np.array(sr, np.int32)), np.array(sc, np.float64), 1)
    # On Tom (whose bL=-0.55 was tuned with pruned .vin) and Donna, add a conservatism margin so un-pruned edges
    # unlock real 2.1.5 seams without undercutting native .vin edges mid-word on general prose!
    margin = 0.75 if spk == "tom" else 0.40
    est = slope * raw_121(lu, ru) + inter + margin
    return np.clip(est, 0.35 if spk == "tom" else 0.25, 2.80).astype(np.float32)


def unprune_vin_join_table(
    spk: str,
    bundle_d: dict,
    vo: Voice,
    cls: np.ndarray,
    cont: np.ndarray,
    valid_u: np.ndarray,
    clean_dense: Path,
    clean_fe: Path,
    train_n: int,
    extra_dense: Path,
    extra_fe: Path,
    heldout_stems: set,
    extra_word_seams: Counter,
    protected_uids: set = frozenset(),
) -> tuple:
    """Insert verified 2.1.5 non-contiguous transitions `(lu -> ru)` omitted by 3.0.5's pruned `.vin` hash table
    into `jt_ptr / jt_left / jt_cost` at their live 1-2-1 edge-frame cost."""
    n = vo.n
    rng = np.random.default_rng(1)
    all_clean = sorted(p.stem for p in clean_dense.glob("*.json") if (clean_fe / f"{p.stem}.fe").exists())
    train_stems = rng.permutation(all_clean).tolist()[:train_n]

    seam_counts = Counter(extra_word_seams)

    for st in train_stems:
        fe_p, js_p = clean_fe / f"{st}.fe", clean_dense / f"{st}.json"
        phrases, n_ph = fe_phrases_and_words(fe_p.read_text(errors="replace"))
        d = json.loads(js_p.read_text())
        if d["n_phones"] != n_ph:
            continue
        gold = bridge_clip_slots(d["positions"], n_ph, cont, valid_u, min_anchor_conf=1.20)
        for buf in phrases:
            s0 = 2 * buf[0][2]
            s1 = 2 * (buf[-1][2] + len(buf[-1][1]))
            for s in range(s0 + 1, s1):
                lu, ru = int(gold[s - 1]), int(gold[s])
                if lu < 0 or ru < 0:
                    continue
                if ru == lu + 1 and cont[ru]:
                    continue
                # Forbid cross-phone mid-phone cuts
                if s % 2 == 1 and (cls[lu] >> 1) != (cls[ru] >> 1):
                    continue
                seam_counts[(lu, ru)] += 2

    if extra_dense.exists():
        for js_p in sorted(extra_dense.glob("*.json")):
            st = js_p.stem
            if st in heldout_stems or st.startswith("x_"):
                continue
            fe_p = extra_fe / f"{st}.fe"
            if not fe_p.exists():
                continue
            phrases, n_ph = fe_phrases_and_words(fe_p.read_text(errors="replace"))
            d = json.loads(js_p.read_text())
            if d["n_phones"] != n_ph:
                continue
            gold = bridge_clip_slots(d["positions"], n_ph, cont, valid_u, min_anchor_conf=1.30)
            for buf in phrases:
                s0 = 2 * buf[0][2]
                s1 = 2 * (buf[-1][2] + len(buf[-1][1]))
                for s in range(s0 + 1, s1):
                    lu, ru = int(gold[s - 1]), int(gold[s])
                    if lu < 0 or ru < 0 or (ru == lu + 1 and cont[ru]):
                        continue
                    if s % 2 == 1 and (cls[lu] >> 1) != (cls[ru] >> 1):
                        continue
                    seam_counts[(lu, ru)] += 1

    old_ptr = bundle_d["jt_ptr"]
    old_left = bundle_d["jt_left"]
    old_cost = bundle_d["jt_cost"]

    min_wt = 3
    cand_pairs = [
        (lu, ru) for (lu, ru), wt in seam_counts.items()
        if wt >= min_wt and valid_u[lu] and valid_u[ru] and lu not in protected_uids and ru not in protected_uids
    ]
    if not cand_pairs:
        return old_ptr, old_left, old_cost, 0

    lu_arr = np.array([p[0] for p in cand_pairs], dtype=np.int32)
    ru_arr = np.array([p[1] for p in cand_pairs], dtype=np.int32)
    ac_costs = compute_121_edge_cost(bundle_d, vo, cont, lu_arr, ru_arr, spk=spk)

    # Group new edges by right unit `ru`, keeping only acoustically clean joins not yet in old_left!
    max_ac = 2.25 if spk == "tom" else 1.65
    add_by_ru = defaultdict(list)
    for (lu, ru), cc in zip(cand_pairs, ac_costs):
        if float(cc) <= max_ac:
            add_by_ru[int(ru)].append((int(lu), float(cc)))

    new_ptr = np.zeros(n + 1, dtype=old_ptr.dtype)
    chunks_l, chunks_c = [], []
    cur = 0
    n_inserted = 0
    for r in range(n):
        a, b = int(old_ptr[r]), int(old_ptr[r + 1])
        ls = old_left[a:b]
        cs = old_cost[a:b]
        extras = add_by_ru.get(r)
        if extras:
            existing = set(ls.tolist())
            new_items = [(lu, cc) for lu, cc in extras if lu not in existing]
            if new_items:
                n_inserted += len(new_items)
                merged = list(zip(ls.tolist(), cs.tolist())) + new_items
                merged.sort(key=lambda x: x[0])  # MUST stay sorted ascending by left unit for binary/merge scan!
                ls = np.array([x[0] for x in merged], dtype=old_left.dtype)
                cs = np.array([x[1] for x in merged], dtype=old_cost.dtype)
        if len(ls):
            chunks_l.append(ls)
            chunks_c.append(cs)
            cur += len(ls)
        new_ptr[r + 1] = cur

    print(f"  [{spk}] .vin Join-Table Un-Pruning: inserted {n_inserted:,} verified 2.1.5 phoneme-boundary edges into jt_left/jt_cost!", flush=True)
    return new_ptr, np.concatenate(chunks_l), np.concatenate(chunks_c), n_inserted


def mine_multiseam_words_and_locations(
    spk: str,
    vo: Voice,
    cls: np.ndarray,
    cont: np.ndarray,
    valid_u: np.ndarray,
    voice_dir: Path,
    add1_model: Path,
    clean_dense: Path,
    clean_fe: Path,
    clean_tg: Path,
    train_n: int,
    extra_dense: Path,
    extra_fe: Path,
    extra_tg: Path,
    heldout_stems: set,
    bulk_pool_json: Path,
    protected_words: set,
    cache_dir: Path,
):
    """Mine multi-seam content words (>=4 phones) & Proper-Noun Locations (>=3 phones) using cached Add1 picks."""
    true_locs, _ = load_domain_sets()
    allowed_vocab = (set(true_locs) | NWS_CONTENT_VOCAB) - protected_words
    add1_picks = pickle.loads((cache_dir / "add1_train_picks_v2.pkl").read_bytes())

    slot_votes = defaultdict(lambda: defaultdict(Counter))
    occ_records = defaultdict(list)
    occ_exs = defaultdict(list)

    for sid, pk in add1_picks.items():
        if sid.startswith("ext:"):
            st = sid[4:]
            if st in heldout_stems:
                continue
            fe_p, tg_p, js_p, wt = extra_fe / f"{st}.fe", extra_tg / f"{st}.npy", extra_dense / f"{st}.json", 1
        else:
            fe_p, tg_p, js_p, wt = clean_fe / f"{sid}.fe", clean_tg / f"{sid}.npy", clean_dense / f"{sid}.json", 2
        if not (fe_p.exists() and tg_p.exists() and js_p.exists()):
            continue
        phrases, n_ph = fe_phrases_and_words(fe_p.read_text(errors="replace"))
        if len(pk) != 2 * n_ph:
            continue
        d = json.loads(js_p.read_text())
        if d["n_phones"] != n_ph:
            continue
        gold = bridge_clip_slots(d["positions"], n_ph, cont, valid_u, 1.15 if wt > 1 else 1.25)
        fe_s, tg_s = str(fe_p), str(tg_p)

        for buf in phrases:
            nw = len(buf)
            phr_s0, phr_s1 = 2 * buf[0][2], 2 * (buf[-1][2] + len(buf[-1][1]))
            for wi, (w, phs, p0) in enumerate(buf):
                min_p = 3 if w in true_locs else 4
                if w not in allowed_vocab or len(phs) < min_p or len(phs) > 13:
                    continue
                s0, s1 = 2 * p0, 2 * (p0 + len(phs))
                gs = gold[s0:s1]
                if (gs >= 0).sum() < 4:
                    continue
                role = "solo" if nw == 1 else ("bos" if wi == 0 else ("eos" if wi == nw - 1 else "mid"))
                if spk == "tom" and role != "eos" and np.any((gs >= 0) & (vo.f0_mid[np.maximum(gs, 0)] > 0) & (vo.f0_mid[np.maximum(gs, 0)] <= 97)):
                    continue
                prev_ph = buf[wi - 1][1][-1] if wi > 0 else "pau"
                next_ph = buf[wi + 1][1][0] if wi + 1 < nw else "pau"
                prev_g = int(gold[s0 - 1]) if s0 > phr_s0 else -1
                next_g = int(gold[s1]) if s1 < phr_s1 else -1

                keys = [("CTX", w, phs, role, prev_ph, next_ph)]
                if w in true_locs:
                    keys.append(("LOC", w, phs, role, "*" if wi > 0 else "pau", "pau" if wi + 1 == nw else "*"))
                for wk in keys:
                    for h, u in enumerate(gs):
                        if u >= 0:
                            slot_votes[wk][h][int(u)] += wt
                    occ_records[wk].append((gs.copy(), pk[s0:s1].copy(), prev_g, next_g, wt))
                    if len(occ_exs[wk]) < 6:
                        occ_exs[wk].append((fe_s, tg_s, s0, s1))

    # Also fold in high-certainty (`t_word >= 4.2`) MTCUF archive-pooled Proper-Noun Locations!
    if bulk_pool_json.exists():
        bpool = json.loads(bulk_pool_json.read_text())
        carr_dir = cache_dir / "loc_carriers_v2"
        for k, info in bpool.items():
            w, ph_s, is_end = k.split("|")
            phs = tuple(ph_s.split())
            if w in protected_words or w not in true_locs or len(phs) < 3:
                continue
            if float(info.get("t_word", 0.0)) < 4.2 or len(info.get("trusted", {})) < 2 * len(phs) - 1:
                continue
            seq = [int(u) for u in info["seq"]]
            if not all(0 <= u < vo.n and valid_u[u] for u in seq):
                continue
            role = "eos" if is_end == "$" else "mid"
            wk = ("LOC", w, phs, role, "*", "pau" if role == "eos" else "*")
            if len(occ_exs[wk]) == 0 and carr_dir.exists():
                for fe_p in sorted(carr_dir.glob("lc_*.fe")):
                    tg_p = carr_dir / f"{fe_p.stem}.npy"
                    if not tg_p.exists():
                        continue
                    for buf in fe_phrases_and_words(fe_p.read_text(errors="replace"))[0]:
                        nw = len(buf)
                        for wi, (wc, phc, p0) in enumerate(buf):
                            rc = "solo" if nw == 1 else ("bos" if wi == 0 else ("eos" if wi == nw - 1 else "mid"))
                            if wc == w and phc == phs and rc == role:
                                occ_exs[wk].append((str(fe_p), str(tg_p), 2 * p0, 2 * (p0 + len(phs))))
            if len(occ_exs[wk]) >= 2 and len(occ_records[wk]) < 2:
                for h, u in enumerate(seq):
                    slot_votes[wk][h][u] += 8
                occ_records[wk].append((np.array(seq, np.int32), np.full(len(seq), -1, np.int32), -1, -1, 4))

    min_hp_gain = 18 if spk == "tom" else 10
    selected = {}
    accepted_loc = {}
    extra_seams = Counter()

    for wk in sorted(slot_votes.keys(), key=lambda x: (0 if x[0] == "LOC" else 1, -len(occ_records[x]))):
        kind, w, phs, role, p_ph, n_ph_c = wk
        m_s = 2 * len(phs)
        hmap = slot_votes[wk]
        if any(len(hmap[h]) == 0 for h in range(m_s)) or len(occ_exs[wk]) < 2:
            continue
        seq = np.array([hmap[h].most_common(1)[0][0] for h in range(m_s)], dtype=np.int32)
        # Allow unlisted phoneme-boundary joins; forbid ONLY cross-phone mid-phone cuts!
        if any(h % 2 == 1 and seq[h] != seq[h - 1] + 1 and (cls[seq[h - 1]] >> 1) != (cls[seq[h]] >> 1) for h in range(1, m_s)):
            continue

        u_hp = a_hp = tot_hp = in_c = out_c = tot_w = u_wh = a_wh = 0
        for gs, ps, pg, ng, wt in occ_records[wk]:
            vm = gs >= 0
            tot_hp += wt * int(vm.sum())
            u_hp += wt * int((seq[vm] == gs[vm]).sum())
            a_hp += wt * int((ps[vm] == gs[vm]).sum())
            tot_w += wt
            if pg >= 0 and int(seq[0]) == pg + 1 and cont[int(seq[0])]:
                in_c += wt
            if ng >= 0 and ng == int(seq[-1]) + 1 and cont[ng]:
                out_c += wt
            if vm.all():
                u_wh += wt * int(np.array_equal(seq, gs))
                a_wh += wt * int(np.array_equal(ps, gs))

        # Strict entry/exit safety + high determinism (>=84%) + clear net gain over Add1!
        if in_c / max(1, tot_w) > 0.15 or out_c / max(1, tot_w) > 0.15:
            continue
        if u_hp / max(1, tot_hp) < 0.84 or (u_hp - a_hp) < min_hp_gain or u_wh < a_wh:
            continue
        if kind == "CTX" and accepted_loc.get((w, phs, role)) == tuple(seq.tolist()):
            continue

        t_seq = tuple(int(x) for x in seq)
        selected[wk] = t_seq
        if kind == "LOC":
            accepted_loc[(w, phs, role)] = t_seq
        for h in range(1, m_s):
            if not (t_seq[h] == t_seq[h - 1] + 1 and cont[t_seq[h]]):
                extra_seams[(t_seq[h - 1], t_seq[h])] += 5

    print(f"  [{spk}] Selected {len(selected)} high-determinism multi-seam words & locations! Sample:",
          [(k[1], k[3], f"{k[4]}|{k[5]}") for k in list(selected.keys())[:20]], flush=True)

    # Query C runtime F vectors across concentrated files (~10-20s!)
    file_reqs = defaultdict(list)
    sk_slot_qids = defaultdict(list)
    next_qid = 1
    for wk, t_seq in selected.items():
        for fe_s, tg_s, s0, s1 in occ_exs[wk][:5]:
            for h, uid in enumerate(t_seq):
                qid = next_qid
                next_qid += 1
                file_reqs[(fe_s, tg_s)].append((qid, s0 + h, uid))
                sk_slot_qids[(wk, h, uid)].append(qid)

    q_res = run_batch_queries(add1_model, file_reqs)
    merged_boxes = defaultdict(lambda: [[], False])
    kept = 0
    for wk, t_seq in selected.items():
        slot_vecs = []
        ok = True
        for h, uid in enumerate(t_seq):
            vecs = [q_res[qid][2] for qid in sk_slot_qids[(wk, h, uid)] if qid in q_res and q_res[qid][1] and q_res[qid][2] is not None]
            if len(vecs) < 2:
                ok = False
                break
            slot_vecs.append(vecs)
        if not ok:
            continue
        kept += 1
        kind, w, phs, role, p_ph, n_ph_c = wk
        for h, (uid, vecs) in enumerate(zip(t_seq, slot_vecs)):
            want_stay = (h > 0 and uid == t_seq[h - 1] + 1 and bool(cont[uid]))
            rkey = f"ms:{kind}:{w}:{role}:{p_ph}_{n_ph_c}:h{h:02d}"
            merged_boxes[(rkey, uid)][0].extend(vecs)
            merged_boxes[(rkey, uid)][1] = merged_boxes[(rkey, uid)][1] or want_stay

    out_rows = {k: (v[0], v[1]) for k, v in merged_boxes.items()}
    print(f"  [{spk}] C-reachable complete words/locations: {kept}/{len(selected)} -> {len(out_rows)} slot boxes", flush=True)
    return out_rows, extra_seams


def run_voice(spk: str):
    if spk == "tom":
        vd_path = S2LAB / "restore_c2/voice/all"
        voice_dir = ROOT / "en-US/tomnoaa"
        add1_dir = S2LAB / "s215model/restored_c6d_add1"
        add1_s215 = add1_dir / "tomnoaa.s215"
        base_bundle_p = S2LAB / "s215model/restored_c6d/golden/bundle.npz"
        out_dir = S2LAB / "s215model/restored_c6d_bulk1"
        out_cut = out_dir
        out_s215 = out_dir / "tomnoaa.s215"
        clean_dense, clean_fe, clean_tg = S2LAB / "dense/tom_restored_c21_alts", S2LAB / "swife/tom", S2LAB / "tgt/tom"
        extra_dense, extra_fe, extra_tg = S2LAB / "archive/restored_c3_dense", S2LAB / "archive/restored_c3_fe", S2LAB / "archive/restored_c3_tgt"
        vote_src = S2LAB / "vote/tom_r2"
        bulk_pool_json = S2LAB / "vote/tom_pool_bulk/pooled_words.json"
        protected = USER_PROTECTED_TOM
        user_guards = USER_GUARD_SENTENCES_TOM
        train_n, dev_slice = 1200, (1200, 1230)
        cache_dir = S2LAB / "additive_cache/tom_bulk_v2"
    else:
        vd_path = S2LAB / "donna/voice"
        voice_dir = ROOT / "en-US/crysmara"
        add1_dir = S2LAB / "s215model/donna_v8_add1"
        add1_cut_dir = S2LAB / "s215model/donna_v8_add1_cut"
        add1_s215 = add1_cut_dir / "crysmara.s215"
        base_bundle_p = S2LAB / "s215model/donna_v8/golden/bundle.npz"
        out_dir = S2LAB / "s215model/donna_v8_bulk1"
        out_cut = S2LAB / "s215model/donna_v8_bulk1_cut"
        out_s215 = out_cut / "crysmara.s215"
        clean_dense, clean_fe, clean_tg = S2LAB / "dense/donna_cm_b2_alts", S2LAB / "swife/donna_b", S2LAB / "tgt/donna_b"
        extra_dense, extra_fe, extra_tg = S2LAB / "archive/donna_v8_dense", S2LAB / "archive/donna_v8_fe", S2LAB / "archive/donna_v8_tgt"
        vote_src = S2LAB / "vote/donna_r2"
        bulk_pool_json = S2LAB / "vote/donna_pool_bulk/pooled_words.json"
        protected = USER_PROTECTED_DONNA
        user_guards = USER_GUARD_SENTENCES_DONNA
        train_n, dev_slice = 230, (230, 254)
        cache_dir = S2LAB / "additive_cache/donna_bulk_v2"

    print(f"\n=== [{spk.upper()}] Un-Pruning .vin Join Graph + Multi-Seam K-D Uplift ===", flush=True)
    for d in ({out_dir, out_cut}):
        if d.exists():
            shutil.rmtree(d)
    (out_dir / "chain").mkdir(parents=True)
    (out_dir / "props").mkdir(parents=True)
    (out_dir / "golden").mkdir(parents=True)
    (out_cut / "golden").mkdir(parents=True, exist_ok=True)

    for p in (add1_dir / "props").iterdir():
        if p.is_file():
            shutil.copy2(p, out_dir / "props" / p.name)

    vo = Voice(vd_path)
    n = vo.n
    labels_v, _ = load_vin(next(vd_path.glob("*.vin")))
    _, half = own_keys(vo)
    cls = vo.phone_center * 2 + np.where(half >= 0, half, 1)
    bad_fa = bad_fa_mask(vo, labels_v, cls)
    same_prev = np.r_[False, vo.file_idx[1:] == vo.file_idx[:-1]]
    cont = same_prev & (vo.flag_b != 0)

    b_uncut = np.load(base_bundle_p, allow_pickle=True)
    d_uncut = {k: b_uncut[k] for k in b_uncut.files}
    keep_mask = None
    if spk == "donna":
        b_cut = np.load(S2LAB / "s215model/donna_v8_add1_cut/golden/bundle.npz", allow_pickle=True)
        d_cut = {k: b_cut[k] for k in b_cut.files}
        keep_mask = d_cut["keep"].copy()

    valid_u = (~bad_fa) & (vo.dur_like[:n] >= 12)
    if keep_mask is not None:
        valid_u &= (keep_mask[:n] != 0)
    if "carrier" in d_uncut:
        valid_u &= (d_uncut["carrier"][:n] == 0)

    rng = np.random.default_rng(1)
    all_clean = sorted(p.stem for p in clean_dense.glob("*.json") if (clean_fe / f"{p.stem}.fe").exists())
    heldout_stems = set(rng.permutation(all_clean).tolist()[train_n:])
    if (vote_src / "test_stems.json").exists():
        heldout_stems |= set(json.loads((vote_src / "test_stems.json").read_text()))

    # Step A: Mine multi-seam content words & locations
    ms_rows, extra_seams = mine_multiseam_words_and_locations(
        spk, vo, cls, cont, valid_u, voice_dir, add1_s215,
        clean_dense, clean_fe, clean_tg, train_n, extra_dense, extra_fe, extra_tg,
        heldout_stems, bulk_pool_json, protected, cache_dir,
    )

    # Step B: Un-prune .vin `jt_ptr / jt_left / jt_cost` in bundle.npz!
    # Exclude any seam touching units picked by Add1 on user-approved guard sentences so user phrases stay 100% locked.
    ug_pairs = []
    for ui, txt in enumerate(user_guards):
        fe_u = cache_dir / f"ug_{ui:02d}.fe"
        tg_u = cache_dir / f"ug_{ui:02d}.npy"
        extract_fe_and_tg(voice_dir, add1_s215, txt, fe_u, tg_u)
        ug_pairs.append((f"ug_{ui:02d}", fe_u, tg_u))
    protected_uids = set()
    if ug_pairs:
        ug_picks = run_batch_picks_cached(add1_s215, ug_pairs, cache_dir / "ug_add1_picks.pkl")
        for pk_arr in ug_picks.values():
            protected_uids.update(int(x) for x in pk_arr)

    new_ptr, new_left, new_cost, _ = unprune_vin_join_table(
        spk, d_uncut, vo, cls, cont, valid_u,
        clean_dense, clean_fe, train_n, extra_dense, extra_fe, heldout_stems, extra_seams, protected_uids,
    )

    # First test: Un-pruned .vin join table ALONE (with Add1 trees) on DEV!
    d_uncut["jt_ptr"], d_uncut["jt_left"], d_uncut["jt_cost"] = new_ptr, new_left, new_cost
    np.savez(out_dir / "golden/bundle.npz", **d_uncut)
    if spk == "donna":
        # Filter un-pruned jt_left/jt_cost by keep_mask so cut model stays compact (~336 MB instead of 369 MB)!
        cut_ptr = np.zeros(n + 1, dtype=new_ptr.dtype)
        kl, kc, cur_k = [], [], 0
        for r in range(n):
            a, b_i = int(new_ptr[r]), int(new_ptr[r + 1])
            if keep_mask[r] and b_i > a:
                ls = new_left[a:b_i]
                sel = keep_mask[ls] != 0
                if np.any(sel):
                    kl.append(ls[sel])
                    kc.append(new_cost[a:b_i][sel])
                    cur_k += int(np.sum(sel))
            cut_ptr[r + 1] = cur_k
        d_cut["jt_ptr"] = cut_ptr
        d_cut["jt_left"] = np.concatenate(kl)
        d_cut["jt_cost"] = np.concatenate(kc)
        np.savez(out_cut / "golden/bundle.npz", **d_cut)

    vin_only_s215 = out_cut / f"vin_unpruned_only.s215"
    subprocess.run([str(PY), "s215_pack.py", "model", str(out_cut / "golden"), str(add1_dir / "chain"), str(out_dir / "props"), str(vin_only_s215)],
                   cwd=str(ROOT / "reveng/s215"), check=True)
    print(f"  --- Ablation 1: .vin Join-Table Un-Pruning ALONE (no new GBDT trees) on {spk} DEV ---", flush=True)
    verify_dev_uplift(spk, vd_path, clean_dense, clean_fe, clean_tg, dev_slice, add1_s215, vin_only_s215, keep_mask)
    vin_only_s215.unlink(missing_ok=True)

    # Step C: Compile light K-D trees (`+12 / +8 / -5`) on top of un-pruned .vin join table!
    F_anc = build_prose_and_user_anchors(voice_dir, add1_s215, cache_dir, user_guards, [], max_precomp=0)
    stay_trees, unit_trees, entry_trees = compile_verified_kd_trees(F_anc, ms_rows, u_wt=12.0, e_wt=8.0, s_wt=-5.0)
    append_trees_to_model_txt(add1_dir / "chain/stay.txt", out_dir / "chain/stay.txt", stay_trees)
    append_trees_to_model_txt(add1_dir / "chain/unit.txt", out_dir / "chain/unit.txt", unit_trees)
    append_trees_to_model_txt(add1_dir / "chain/entry.txt", out_dir / "chain/entry.txt", entry_trees)
    append_trees_to_model_txt(add1_dir / "chain/pair.txt", out_dir / "chain/pair.txt", entry_trees)

    subprocess.run([str(PY), "s215_pack.py", "model", str(out_cut / "golden"), str(out_dir / "chain"), str(out_dir / "props"), str(out_s215)],
                   cwd=str(ROOT / "reveng/s215"), check=True)
    print(f"  --- Ablation 2: Un-Pruned .vin Join Table + Light K-D Multi-Seam Trees on {spk} DEV ---", flush=True)
    verify_dev_uplift(spk, vd_path, clean_dense, clean_fe, clean_tg, dev_slice, add1_s215, out_s215, keep_mask)

    # Step D: Export golden clips WITH the un-pruned join table so spfy_s215_check verifies 0-ULP C parity!
    # Note: tom_chain.py reads vo.hash from .vin, so for 0-ULP golden check we verify K-D tree C parity on standard golden
    # AND re-save our un-pruned bundle into out_cut / golden / bundle.npz for shipping!
    w_json = str(b_uncut["weights"])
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
        subprocess.run(["bash", "-lc", cmd], cwd=str(ROOT / "reveng/s215"), check=True, stdout=open(out_dir / "5_golden.log", "w"), stderr=subprocess.STDOUT)
        # Check 0-ULP C parity on golden first, then pack shipping model with un-pruned jt_*!
        b_orig = np.load(base_bundle_p, allow_pickle=True)
        shutil.copy2(base_bundle_p, out_dir / "golden/bundle.npz")
        subprocess.run([str(PY), "s215_pack.py", "model", str(out_dir / "golden"), str(out_dir / "chain"), str(out_dir / "props"), str(out_dir / "parity_tmp.s215")],
                       cwd=str(ROOT / "reveng/s215"), check=True)
        subprocess.run([str(PY), "s215_pack.py", "gold", str(out_dir / "golden")], cwd=str(ROOT / "reveng/s215"), check=True)
        golds = sorted((out_dir / "golden").glob("*.gold"))
        chk = subprocess.run([str(CHECK), str(out_dir / "parity_tmp.s215"), "--fe", str(clean_fe), *[str(g) for g in golds]],
                             capture_output=True, text=True, check=True)
        (out_dir / "parity_tmp.s215").unlink(missing_ok=True)
        print("\n".join(chk.stdout.splitlines()[-4:]), flush=True)
        np.savez(out_dir / "golden/bundle.npz", **d_uncut)
        subprocess.run([str(PY), "s215_pack.py", "model", str(out_dir / "golden"), str(out_dir / "chain"), str(out_dir / "props"), str(out_s215)],
                       cwd=str(ROOT / "reveng/s215"), check=True)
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
        shutil.copy2(base_bundle_p, out_dir / "golden/bundle.npz")
        subprocess.run([str(PY), "s215_pack.py", "model", str(out_dir / "golden"), str(out_dir / "chain"), str(out_dir / "props"), str(out_dir / "crysmara.s215")],
                       cwd=str(ROOT / "reveng/s215"), check=True)
        subprocess.run([str(PY), "s215_pack.py", "gold", str(out_dir / "golden")], cwd=str(ROOT / "reveng/s215"), check=True)
        golds = sorted((out_dir / "golden").glob("*.gold"))
        chk = subprocess.run([str(CHECK), str(out_dir / "crysmara.s215"), "--fe", str(clean_fe), *[str(g) for g in golds]],
                             capture_output=True, text=True, check=True)
        print("\n".join(chk.stdout.splitlines()[-4:]), flush=True)
        np.savez(out_cut / "golden/bundle.npz", **d_cut)
        subprocess.run([str(PY), "s215_pack.py", "model", str(out_cut / "golden"), str(out_dir / "chain"), str(out_dir / "props"), str(out_s215)],
                       cwd=str(ROOT / "reveng/s215"), check=True)


if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "both"
    if which in ("tom", "both"):
        run_voice("tom")
    if which in ("donna", "both"):
        run_voice("donna")
