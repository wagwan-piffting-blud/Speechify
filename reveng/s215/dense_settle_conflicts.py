"""Prosody-aware, audio-settled conflict resolution between clean Wayback clips and off-air archive vote labels.

Fixes both faults of dense_drop_conflicts.py:
  1. Context key includes the 5-word pause-bounded window AND prosodic phrase position (boundary tone + words-to-pause
     bucket), so "the lowest floor," (before a pause) never collides with "the lowest floor of a sturdy building".
  2. Where a clean training clip (80%+ consensus in the same 5-word prosodic window) disagrees with the archive word on
     1+ half-phones, we test BOTH full-word hypotheses head-to-head on up to 12 off-air recordings of that window using
     MTCUF forced-path scoring (same channel/audio as word_ab.py):
       - If off-air audio significantly prefers the archive sequence (mean delta > +2.0 and wins >= 70% of takes), the
         archive word is kept WHOLE.
       - Otherwise the archive word is dropped WHOLE (never single half-phones, preventing half-and-half chimeras).

Usage:
  S215_VD=VOICE MTCUF_DATA=VOICE/mtcuf_data MTCUF_WAYBACK=ARCHIVE_FA MTCUF_MODE=frame RUN_SHIFT_MS=-36 \\
  python dense_settle_conflicts.py CLEAN_DENSE CLEAN_FE POOL_DENSE POOL_FE OUT_DENSE [--train 1200]
"""
import json
import multiprocessing as mp
import os
import re
import sys
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, "/home/wags/Documents/mtcuf/tools")
import wb_dense as WD  # noqa: E402
import wb_tile as W  # noqa: E402
from wb_tile import M  # noqa: E402

import fe_breaks as FB  # noqa: E402

SHIFT = float(os.environ.get("RUN_SHIFT_MS", -36.0)) / 1000.0


def arg(name, default):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def words_with_prosody(ff):
    """[(word, sounds, p0, pause_before, tone, w_to_end_bucket)]"""
    t = ff.read_text(encoding="utf-8", errors="replace")
    bk = FB.breaks(ff)
    toks = list(re.finditer(r"<[^>]*>", t))
    ws, p0 = [], 0
    for k, m in enumerate(toks):
        ph = re.findall(r"([a-z]+)\(p", m[0])
        if not ph:
            continue
        w = re.sub(r"[^a-z0-9']", "", m[0][1:].split()[0].lower())
        pb = "pau(" in t[toks[k - 1].end():m.start()] if k else True
        if p0 < len(bk):
            tone = int(bk[p0, 3])
            w_rem = min(int(bk[p0, 9]), 3)
            end_pct = int(bk[p0, 0])
        else:
            tone, w_rem, end_pct = 0, 3, 0
        ws.append((w, ph, p0, pb, tone, w_rem, end_pct))
        p0 += len(ph)
    return ws


def window_key(ws, k):
    left, right = [], []
    j = k
    while len(left) < 2:
        if ws[j][3] or j == 0:
            left.append("^" if ws[j][3] or j == 0 else "")
            break
        j -= 1
        left.append(ws[j][0])
    j = k
    while len(right) < 2:
        if j + 1 == len(ws) or ws[j + 1][3]:
            right.append("$")
            break
        j += 1
        right.append(ws[j][0])
    w, ph, _, _, tone, w_rem, end_pct = ws[k]
    return f"{' '.join(reversed(left))} [{w}:{' '.join(ph)}|t{tone}w{w_rem}p{end_pct}] {' '.join(right)}"


_SETTLE_CTX = None


def score_ab_on_archive(fa_dir, pf_dir, occs, seq_arch, seq_clean, threads=1, max_takes=8):
    """Compare seq_arch vs seq_clean across up to max_takes archive takes; >0 favors seq_arch."""
    M.lib()
    M.set_threads(threads)
    deltas = []
    for stem, wi, ph in occs[:max_takes]:
        wav_p = fa_dir / f"{stem}.wav"
        tg_p = fa_dir / f"{stem}.TextGrid"
        fe_p = pf_dir / f"{stem}.fe"
        if not (wav_p.exists() and tg_p.exists() and fe_p.exists()):
            continue
        try:
            fw, _ = WD.fe_words(fe_p)
            words, _ = W.tg_tiers(stem)
            f2g = {a: b for ch in WD.chunks(fw, words) for a, b in ch}
        except Exception:
            continue
        if wi not in f2g or wi >= len(fw) or fw[wi][1] != ph:
            continue
        span = [k for k in (wi - 1, wi, wi + 1) if k in f2g and 0 <= k < len(fw) and (k == wi or not fw[max(k, wi)][2])]
        t0_s = max(0.0, words[f2g[span[0]]][1] + SHIFT - 0.15)
        t1_s = words[f2g[span[-1]]][2] + SHIFT + 0.15
        x, sr = sf.read(wav_p, dtype="float32")
        if x.ndim > 1:
            x = x.mean(axis=1)
        s0, s1 = int(t0_s * sr), min(len(x), int(t1_s * sr))
        if s1 - s0 < 400:
            continue
        obs = M.bandpass(x[s0:s1])
        labels, starts, at = [], [], None
        for k in span:
            lb, st = WD.word_positions(fw[k][1], words[f2g[k]][1] + SHIFT - t0_s, words[f2g[k]][2] + SHIFT - t0_s, [])
            if k == wi:
                at = len(labels)
            labels += lb
            starts += st
        if at is None:
            continue
        starts = np.asarray(starts, np.int64)
        try:
            sgn, sums, pools = W.evidence_sums(obs, labels, starts)
            kept = W.prune(pools, sums)
        except Exception:
            continue
        scores = []
        for seq in (seq_arch, seq_clean):
            kc = [list(k_) for k_ in kept]
            valid = True
            for h, u in enumerate(seq):
                if u is not None and u >= 0:
                    kc[at + h] = [int(u)]
            if not valid:
                scores.append(np.nan)
                continue
            try:
                r = W.decode_obs(obs, labels, starts, [0] * len(labels), kept=kc, sgn=sgn)
                scores.append(float(r["score"]) if r else np.nan)
            except Exception:
                scores.append(np.nan)
        if np.isfinite(scores[0]) and np.isfinite(scores[1]):
            deltas.append(scores[0] - scores[1])
    return deltas


def _settle_worker(case_id):
    fa_dir, pf_dir, occs_map = _SETTLE_CTX
    occs = occs_map[case_id]
    if len(occs) < 3:
        return case_id, []
    key, arch_seq, clean_seq = case_id
    return case_id, score_ab_on_archive(fa_dir, pf_dir, occs, arch_seq, clean_seq, threads=1, max_takes=8)


def main():
    global _SETTLE_CTX
    cd, cf, pd, pf, out = (Path(x) for x in sys.argv[1:6])
    min_conf, n_train = float(arg("--min-conf", 1.0)), int(arg("--train", 0))
    procs = int(arg("--procs", 6))
    fa_dir = Path(os.environ.get("MTCUF_WAYBACK", "/home/wags/ctmp/s2lab/archive/tom_r2_fa"))
    W.WAYBACK = fa_dir

    stems = sorted(p.stem for p in cd.glob("*.json") if (cf / f"{p.stem}.fe").exists())
    if n_train:
        stems = np.random.default_rng(1).permutation(stems).tolist()[:n_train]

    def _load_clean(s):
        lab = {(q["p"], q["h"]): q["unit"] for q in json.loads((cd / f"{s}.json").read_text())["positions"]
               if q["unit"] >= 0 and q["conf"] >= min_conf}
        return lab, words_with_prosody(cf / f"{s}.fe")

    seen = defaultdict(Counter)
    with ThreadPoolExecutor(16) as ex:
        for lab, ws in ex.map(_load_clean, stems):
            for k, (w, ph, q0, *_) in enumerate(ws):
                key = window_key(ws, k)
                for j in range(2 * len(ph)):
                    u = lab.get((q0 + j // 2, j % 2))
                    if u is not None:
                        seen[key, j][u] += 1

    truth = {}
    for kj, c in seen.items():
        u, cnt = c.most_common(1)[0]
        if cnt >= 0.8 * sum(c.values()):
            truth[kj] = u

    # First pass: collect distinct conflicting (key, arch_seq, clean_seq) cases and archive occurrences (cache parsed archive)
    conflicts = {}
    occs_by_case = defaultdict(list)
    archive_files = sorted(pd.glob("*.json"))

    def _load_arch(f):
        ff = pf / f"{f.stem}.fe"
        d = json.loads(f.read_text())
        ws = words_with_prosody(ff) if ff.exists() else None
        return f, d, ws

    with ThreadPoolExecutor(16) as ex:
        arch_loaded = list(ex.map(_load_arch, archive_files))

    for f, d, ws in arch_loaded:
        if ws is None:
            continue
        pos = {(q["p"], q["h"]): q for q in d["positions"]}
        for k, (w, ph, q0, *_) in enumerate(ws):
            nh = 2 * len(ph)
            arch_seq = tuple(pos.get((q0 + j // 2, j % 2), {}).get("unit", -1) for j in range(nh))
            if all(u < 0 for u in arch_seq):
                continue
            key = window_key(ws, k)
            clean_seq = tuple(truth.get((key, j), -1) for j in range(nh))
            diffs = [j for j in range(nh) if arch_seq[j] >= 0 and clean_seq[j] >= 0 and arch_seq[j] != clean_seq[j]]
            if diffs:
                case_id = (key, arch_seq, clean_seq)
                conflicts[case_id] = diffs
                if len(occs_by_case[case_id]) < 16:
                    occs_by_case[case_id].append((f.stem, k, ph))

    ordered_cases = [kv[0] for kv in sorted(conflicts.items(), key=lambda kv: -len(occs_by_case[kv[0]]))]
    testable = [cid for cid in ordered_cases if len(occs_by_case[cid]) >= 3]
    print(f"Found {len(conflicts)} distinct prosody-matched clean-vs-archive conflict patterns "
          f"({len(testable)} with >=3 archive takes; {len(conflicts) - len(testable)} rare <3-take deferred to clean); "
          f"settling on {procs} workers...", flush=True)
    _SETTLE_CTX = (fa_dir, pf, occs_by_case)
    deltas_by_case = {}
    if testable:
        with mp.get_context("fork").Pool(min(procs, len(testable))) as pool:
            for cid, deltas in pool.imap_unordered(_settle_worker, testable, chunksize=2):
                deltas_by_case[cid] = deltas

    keep_arch = set()
    for case_id in ordered_cases:
        diffs = conflicts[case_id]
        key, arch_seq, clean_seq = case_id
        deltas = deltas_by_case.get(case_id, [])
        if len(deltas) >= 3:
            da = np.array(deltas)
            win_share = float(np.mean(da > 0))
            mean_d = float(da.mean())
            if mean_d > 2.0 and win_share >= 0.70:
                keep_arch.add(case_id)
                verdict = f"KEEP ARCHIVE (mean +{mean_d:.1f}, wins {int((da>0).sum())}/{len(da)})"
            else:
                verdict = f"DROP ARCHIVE -> CLEAN WINS/TIES (mean {mean_d:+.1f}, wins {int((da>0).sum())}/{len(da)})"
        else:
            verdict = f"DROP ARCHIVE (n_audio={len(deltas)}, defer to clean)"
        if len(occs_by_case[case_id]) >= 5 or "doppler" in key or "lowest" in key or "national" in key:
            print(f"   [{verdict}] {key} diffs@{diffs}: arch={list(arch_seq)} vs clean={list(clean_seq)}", flush=True)

    # Second pass: write OUT_DENSE dropping whole words where clean won
    out.mkdir(parents=True, exist_ok=True)
    n_tot = w_drop = h_drop = w_kept_audio = 0
    for f, d, ws in arch_loaded:
        if ws is not None:
            pos = {(q["p"], q["h"]): q for q in d["positions"]}
            for k, (w, ph, q0, *_) in enumerate(ws):
                nh = 2 * len(ph)
                qs = [pos.get((q0 + j // 2, j % 2)) for j in range(nh)]
                lab = [q for q in qs if q is not None and q["unit"] >= 0]
                if not lab:
                    continue
                n_tot += len(lab)
                key = window_key(ws, k)
                arch_seq = tuple(q["unit"] if q is not None else -1 for q in qs)
                clean_seq = tuple(truth.get((key, j), -1) for j in range(nh))
                case_id = (key, arch_seq, clean_seq)
                if case_id in conflicts:
                    if case_id in keep_arch:
                        w_kept_audio += 1
                    else:
                        w_drop += 1
                        h_drop += len(lab)
                        for q in lab:
                            q["unit"], q["conf"] = -1, 0.0
        (out / f.name).write_text(json.dumps(d))
    print(f"Done -> {out}: {n_tot} archive labels; {w_drop} words ({h_drop} hp, {100*h_drop/max(n_tot,1):.2f}%) dropped whole; "
          f"{w_kept_audio} conflicting archive word instances KEPT by off-air audio proof.", flush=True)


if __name__ == "__main__":
    main()
