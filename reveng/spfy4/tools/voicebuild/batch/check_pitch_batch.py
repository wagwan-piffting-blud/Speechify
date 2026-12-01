"""Pre-build gate on the pitch batch: did the registers actually separate?

⭐ This can be answered WITHOUT a build. Every context inside a line inherits
that line's register, so if the same text rendered at five references comes back
at five distinct pitches, every context in it gains that spread. If the five
collapse onto one pitch, the batch is 3,175 copies of the same defect and
nothing downstream is worth running.

Two other things are checked here because they are cheap and both have bitten
this corpus before:
  TRUNCATION  seconds per token; healthy 0.38-0.42, a truncated line sits near
              0.05 because espeak dropped everything after a decimal
  WITHIN-LINE RANGE  the old batch rendered at 4.79 st against her 6.22; a
              register spread means nothing if each line is internally flat
"""
import argparse
import collections
import glob
import os
import sys

import numpy as np
import soundfile as sf
from concurrent.futures import ProcessPoolExecutor


def stats(path):
    x, sr = sf.read(path, dtype="float64", always_2d=False)
    if x.ndim > 1:
        x = x.mean(axis=1)
    dur = len(x) / sr
    win, hop = int(0.04 * sr), int(0.01 * sr)
    lo, hi = int(sr / 320.0), int(sr / 70.0)
    if len(x) < win * 8:
        return (os.path.basename(path), dur, None, None)
    n = 1 + (len(x) - win) // hop
    idx = np.arange(win)[None, :] + hop * np.arange(n)[:, None]
    fr = x[idx]
    fr = fr - fr.mean(axis=1, keepdims=True)
    nf = 1 << (2 * win - 1).bit_length()
    F = np.fft.rfft(fr, nf, axis=1)
    ac = np.fft.irfft(F * np.conj(F), nf, axis=1)[:, :hi + 1]
    z = ac[:, :1]
    ac = ac / np.where(z <= 0, 1.0, z)
    seg = ac[:, lo:hi + 1]
    k = np.argmax(seg, axis=1)
    pk = seg[np.arange(seg.shape[0]), k]
    f0 = sr / (lo + k).astype(float)
    f0 = f0[pk > 0.42]
    if f0.size < 40:
        return (os.path.basename(path), dur, None, None)
    p10, p50, p90 = np.percentile(f0, [10, 50, 90])
    return (os.path.basename(path), dur, p50,
            12.0 * np.log2(max(p90, 1e-6) / max(p10, 1e-6)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--wavs", default=r"/home/wags/ctmp/st2_pitch/wavs")
    ap.add_argument("--plan", default=r"/home/wags/ctmp/st2_pitch/plan.tsv")
    ap.add_argument("--workers", type=int, default=20)
    a = ap.parse_args()

    text = {}
    for ln in open(a.plan, encoding="utf-8"):
        f = ln.rstrip("\n").split("\t")
        if len(f) >= 3 and f[0] != "stem":
            text[f[0]] = f[2]
    paths = sorted(glob.glob(os.path.join(a.wavs, "*.wav")))
    print(f"{len(paths):,} rendered, {len(text):,} planned")

    rows = []
    with ProcessPoolExecutor(max_workers=a.workers) as ex:
        for r in ex.map(stats, paths, chunksize=8):
            rows.append(r)

    spt, bad = [], []
    for name, dur, med, rng in rows:
        stem = name[:-4]
        t = text.get(stem)
        if not t:
            continue
        n_tok = max(len(t.split()), 1)
        v = dur / n_tok
        spt.append(v)
        if v < 0.15:
            bad.append((stem, round(v, 3), t[:60]))
    spt = np.array(spt)
    print(f"\nTRUNCATION  sec/token p5 {np.percentile(spt, 5):.3f}  "
          f"med {np.median(spt):.3f}  p95 {np.percentile(spt, 95):.3f}"
          f"   suspect(<0.15): {len(bad)}")
    for s in bad[:6]:
        print(f"   {s[0]} {s[1]}  {s[2]}")

    rng = np.array([r[3] for r in rows if r[3] is not None])
    med = np.array([r[2] for r in rows if r[2] is not None])
    print(f"\nWITHIN-LINE F0 range   med {np.median(rng):.2f} st"
          f"   (old batch 4.79, her real 6.22)")
    print(f"BATCH F0 median   p5 {np.percentile(med, 5):.1f}  "
          f"p50 {np.median(med):.1f}  p95 {np.percentile(med, 95):.1f} Hz"
          f"  = {12 * np.log2(np.percentile(med, 95) / np.percentile(med, 5)):.2f} st")

    by_line = collections.defaultdict(list)
    for name, _d, m, _r in rows:
        if m is None:
            continue
        stem = name[:-4]
        if "_" in stem:
            by_line["_".join(stem.split("_")[:2])].append(m)
    spreads = [12 * np.log2(max(v) / min(v))
               for v in by_line.values() if len(v) >= 3]
    if spreads:
        s = np.array(spreads)
        print(f"\n⭐ REGISTER SEPARATION per line ({len(s):,} lines with "
              f">=3 registers)")
        print(f"   spread across a line's registers: p25 "
              f"{np.percentile(s, 25):.2f}  med {np.median(s):.2f}  p75 "
              f"{np.percentile(s, 75):.2f} st")
        print(f"   lines whose registers collapsed (<1 st): "
              f"{100.0 * (s < 1.0).mean():.1f}%")


if __name__ == "__main__":
    main()
