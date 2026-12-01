"""Extract per-half-phone 2.1.5 audio pitch on off-air archive clips using MFA phone-tier alignments.

Unlike clean Wayback clips (where 62% of half-phones have confident unit decodes to interpolate between),
archive vote clips only have unit labels at recurring voted contexts (~10-15% of half-phones). However,
every archive clip in FA_DIR already has forced-aligned word and phone intervals (.TextGrid) alongside its
8 kHz/16 kHz .wav. Using the MFA phone intervals directly gives sub-step F0 accuracy (median |stored - mapped|
= 0.85 stored pitch steps = 0.58 semitones) across ~100% of every archive clip's half-phones.

Output layout matches clip_pitch.py:
  OUT/<stem>.npy: float32 (2 * n_phones, 6) -> [f0_start_hz, f0_mid_hz, f0_end_hz, voiced_share, dur_s, timed]
  OUT/_map.json:  {"a": float, "b": float} where stored_f0 = a + b * ln(Hz)

Usage:
  source tom_env.sh
  S215_VD=... MTCUF_DATA=... python archive_pitch.py FE_DIR DENSE_DIR FA_DIR OUT_DIR [--map CLEAN_MAP.json] [--procs 22]
"""
import json
import os
import sys
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import parselmouth

sys.path.insert(0, "/home/wags/Documents/mtcuf/tools")
import wb_dense as WD  # noqa: E402
import wb_tile as W  # noqa: E402

from rank_fit import Voice  # noqa: E402
from tom_choice import VD, arg  # noqa: E402

FE_DIR = Path(sys.argv[1])
DENSE_DIR = Path(sys.argv[2])
FA_DIR = Path(sys.argv[3])
OUT_DIR = Path(sys.argv[4])
FLOOR = float(arg("--floor", 60.0))
CEIL = float(arg("--ceil", 255.0))
W.WAYBACK = FA_DIR
VO = Voice(VD)


def third(f, lo, hi):
    v = f[lo:hi]
    v = v[v > 0]
    return float(np.median(v)) if len(v) else 0.0


def one(stem):
    dst = OUT_DIR / f"{stem}.npy"
    if dst.exists() and "--overwrite" not in sys.argv:
        return stem, []
    dn_p = DENSE_DIR / f"{stem}.json"
    fe_p = FE_DIR / f"{stem}.fe"
    wav_p = FA_DIR / f"{stem}.wav"
    tg_p = FA_DIR / f"{stem}.TextGrid"
    if not dn_p.exists() or not fe_p.exists() or not wav_p.exists() or not tg_p.exists():
        return stem, []
    try:
        d = json.loads(dn_p.read_text())
        fw, _ = WD.fe_words(fe_p)
        words, phones = W.tg_tiers(stem)
    except (OSError, ValueError):
        return stem, []
    n = 2 * d["n_phones"]
    f2g = {a: b for ch in WD.chunks(fw, words) for a, b in ch}
    if not f2g:
        return stem, []
    ph_t0 = np.array([x[1] for x in phones], dtype=np.float64) if phones else np.zeros(0)
    ph_t1 = np.array([x[2] for x in phones], dtype=np.float64) if phones else np.zeros(0)
    a = np.full(n, -1.0, dtype=np.float64)
    b = np.full(n, -1.0, dtype=np.float64)
    for i, (_, ph, _, p0) in enumerate(fw):
        if i not in f2g or not ph:
            continue
        wt0, wt1 = words[f2g[i]][1], words[f2g[i]][2]
        if wt1 - wt0 < 0.02:
            continue
        idx = np.flatnonzero((ph_t0 >= wt0 - 1e-3) & (ph_t1 <= wt1 + 1e-3))
        if len(idx) == len(ph):
            spans = [(phones[k][1], phones[k][2]) for k in idx]
        else:
            edges = np.linspace(wt0, wt1, len(ph) + 1)
            spans = list(zip(edges[:-1], edges[1:]))
        for k, (pa, pb) in enumerate(spans):
            mid = 0.5 * (pa + pb)
            s0 = 2 * (p0 + k)
            if s0 + 1 < n:
                a[s0], b[s0] = pa, mid
                a[s0 + 1], b[s0 + 1] = mid, pb

    try:
        snd = parselmouth.Sound(str(wav_p))
        pt_ac = snd.to_pitch_ac(time_step=0.004, pitch_floor=FLOOR, pitch_ceiling=CEIL)
        pt_cc = snd.to_pitch_cc(time_step=0.004, pitch_floor=FLOOR, pitch_ceiling=CEIL)
    except Exception:
        return stem, []
    fa, tt = pt_ac.selected_array["frequency"], pt_ac.xs()
    fc = pt_cc.selected_array["frequency"]
    nf = min(len(fa), len(fc), len(tt))
    fa, fc, tt = fa[:nf], fc[:nf], tt[:nf]
    # Reject octave-doubled off-air glottal fry (where autocorrelation jumps 2x above cross-correlation at phrase ends)
    ok_f0 = (fa > 0) & (fc > 0) & (np.maximum(fa, fc) < 1.10 * np.minimum(fa, fc))
    f0 = np.where(ok_f0, 0.5 * (fa + fc), 0.0)
    out = np.zeros((n, 6), np.float32)
    pos = {2 * q["p"] + q["h"]: q for q in d["positions"]}
    pairs = []
    for s in range(n):
        if a[s] < 0 or b[s] <= a[s]:
            continue
        lo, hi = np.searchsorted(tt, [a[s], b[s]])
        if hi - lo < 2:
            continue
        k = max((hi - lo) // 3, 1)
        f = f0[lo:hi]
        out[s] = (
            third(f0, lo, lo + k),
            third(f0, lo + k, hi - k) or third(f0, lo, hi),
            third(f0, hi - k, hi),
            float((f > 0).mean()),
            float(b[s] - a[s]),
            1.0,
        )
        q = pos.get(s)
        # Disk layout: vo.f0_start is center (middle) pitch
        if q and q["conf"] >= 1.0 and 0 <= q["unit"] < VO.n and VO.f0_start[q["unit"]] > 20 and out[s, 1] > 0 and out[s, 3] >= 0.8:
            pairs.append((float(VO.f0_start[q["unit"]]), float(out[s, 1])))
    np.save(dst, out)
    return stem, pairs


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stems = sorted(p.stem for p in DENSE_DIR.glob("*.json") if (FE_DIR / f"{p.stem}.fe").exists())
    pairs, done = [], 0
    with Pool(int(arg("--procs", 22))) as pool:
        for _, pr in pool.imap_unordered(one, stems, chunksize=8):
            pairs += pr
            done += 1
            if done % 500 == 0 or done == len(stems):
                print(f"{done} / {len(stems)} archive clips", flush=True)

    map_in = arg("--map", "")
    if map_in and Path(map_in).exists():
        hm = json.loads(Path(map_in).read_text())
        aa, bb = float(hm["a"]), float(hm["b"])
    else:
        P = np.array(pairs)
        x, y = np.log(P[:, 1]), P[:, 0]
        keep = np.ones(len(x), bool)
        for _ in range(3):
            bb, aa = np.polyfit(x[keep], y[keep], 1)
            r = y - (aa + bb * x)
            keep = np.abs(r) < 3 * np.std(r[keep])
    (OUT_DIR / "_map.json").write_text(json.dumps({"a": aa, "b": bb}))
    if pairs:
        P = np.array(pairs)
        r = np.abs(P[:, 0] - (aa + bb * np.log(P[:, 1])))
        q = np.percentile(r, [50, 80, 90, 95])
        print(f"{len(P)} confident voiced vote half-phones: stored = {aa:.2f} + {bb:.2f} * ln(Hz); "
              f"|stored - mapped| at 50/80/90/95%: {q[0]:.2f} {q[1]:.2f} {q[2]:.2f} {q[3]:.2f} steps", flush=True)


if __name__ == "__main__":
    main()
