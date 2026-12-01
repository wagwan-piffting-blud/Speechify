"""Downsample the Qwen3-TTS batch (24 kHz) to the 8 kHz the VDB is built at.

24000/8000 is exactly 3:1, so `resample_poly(x, 1, 3)` is a single polyphase
decimation with its own anti-alias filter -- no rational approximation, no
fractional phase drift across a 16 s utterance.

Levels are measured on the way through rather than assumed. The build
concatenates these units against her REAL 8 kHz recordings, so a systematic
level offset between the two sources is an audible step at every
synthetic/real seam. The report prints both distributions; `--gain-db` applies
a correction if one is wanted, and defaults to none so the first pass measures
before it changes anything.
"""
import os
import sys
import glob
import argparse
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly


def one(job):
    src, dst, gain = job
    x, sr = sf.read(src, dtype="float64", always_2d=False)
    if x.ndim > 1:
        x = x.mean(axis=1)
    if sr % 8000:
        return (os.path.basename(src), None, None, None, f"sr {sr}")
    y = resample_poly(x, 1, sr // 8000) if sr != 8000 else x
    if gain != 1.0:
        y = y * gain
    peak = float(np.max(np.abs(y))) if y.size else 0.0
    # A downsampled polyphase output can exceed the input peak slightly; clip
    # rather than let soundfile wrap.
    if peak > 0.999:
        y = np.clip(y, -0.999, 0.999)
    rms = float(np.sqrt(np.mean(y * y))) if y.size else 0.0
    sf.write(dst, y.astype(np.float32), 8000, subtype="PCM_16")
    return (os.path.basename(src), peak, rms, len(y) / 8000.0, None)


def survey(paths, n=400):
    """rms/peak distribution of an existing 8 kHz set, for comparison."""
    out = []
    for p in paths[:n]:
        x, sr = sf.read(p, dtype="float64", always_2d=False)
        if x.ndim > 1:
            x = x.mean(axis=1)
        if x.size:
            out.append((float(np.max(np.abs(x))),
                        float(np.sqrt(np.mean(x * x)))))
    return out


def db(v):
    return 20.0 * np.log10(max(v, 1e-9))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--gain-db", type=float, default=0.0)
    ap.add_argument("--compare", default="",
                    help="dir of existing 8 kHz wavs to report beside")
    ap.add_argument("--workers", type=int, default=22)
    a = ap.parse_args()

    os.makedirs(a.out, exist_ok=True)
    srcs = sorted(glob.glob(os.path.join(a.src, "*.wav")))
    gain = 10.0 ** (a.gain_db / 20.0)
    jobs = [(s, os.path.join(a.out, os.path.basename(s)), gain) for s in srcs]
    print(f"{len(jobs)} wavs -> {a.out}   gain {a.gain_db:+.2f} dB", flush=True)

    rows, bad = [], []
    with ProcessPoolExecutor(max_workers=a.workers) as ex:
        for i, r in enumerate(ex.map(one, jobs, chunksize=16), 1):
            if r[4]:
                bad.append((r[0], r[4]))
            else:
                rows.append(r)
            if i % 500 == 0:
                print(f"  {i}/{len(jobs)}", flush=True)

    pk = np.array([r[1] for r in rows])
    rm = np.array([r[2] for r in rows])
    du = np.array([r[3] for r in rows])
    print(f"\nwrote {len(rows)}   failed {len(bad)}")
    for n, why in bad[:10]:
        print(f"  {n}: {why}")
    print(f"duration  min {du.min():.2f}  med {np.median(du):.2f}  "
          f"max {du.max():.2f}  total {du.sum() / 3600:.2f} h")
    print(f"qwen8k    peak p50 {db(np.median(pk)):+.1f} dBFS   "
          f"rms p10/p50/p90 {db(np.percentile(rm, 10)):+.1f} / "
          f"{db(np.median(rm)):+.1f} / {db(np.percentile(rm, 90)):+.1f} dBFS")
    print(f"clipped (peak >= 0.999): {int((pk >= 0.999).sum())}")

    if a.compare:
        for tag, pat in (("st2 8k ", "st2_*.wav"), ("her 8k ", "[a-r]*.wav")):
            ps = sorted(glob.glob(os.path.join(a.compare, pat)))
            if not ps:
                continue
            s = survey(ps)
            if not s:
                continue
            p2 = np.array([v[0] for v in s])
            r2 = np.array([v[1] for v in s])
            print(f"{tag}   peak p50 {db(np.median(p2)):+.1f} dBFS   "
                  f"rms p10/p50/p90 {db(np.percentile(r2, 10)):+.1f} / "
                  f"{db(np.median(r2)):+.1f} / {db(np.percentile(r2, 90)):+.1f}"
                  f" dBFS   (n={len(s)})")


if __name__ == "__main__":
    main()
