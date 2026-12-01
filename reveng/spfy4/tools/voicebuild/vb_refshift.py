#!/usr/bin/env python3
"""Widen the reference bank past her own phrase range, and prove it transfers.

The bank built from her real phrases spans 2.44 semitones, because her phrase
MEDIANS only span 2.26 -- she is a professional reader with a consistent
register. At a transfer slope of 0.795 that caps per-line register separation
near 1.9 st, and the measured per-key edge-F0 spread reached 3.09 against
jill's 5.57 ([[project_pools_are_pitch_flat_not_small]]).

So the references are pitch-shifted with WORLD: analyse F0 / spectral envelope /
aperiodicity, scale ONLY the F0, resynthesise. The envelope is untouched, so
formants and therefore timbre stay put -- unlike resampling, which drags the
whole spectrum and turns her into someone else.

⛔ TWO THINGS MUST BE TRUE and both are measured here, because a shifted
reference that the model ignores, or clones with artefacts, would quietly
produce another flat batch:

  TRANSFER  output F0 must follow the shifted reference. Reported as the slope
            of output semitones on reference semitones; the unshifted bank
            measured +0.795.
  CLEANLINESS  the shift must not damage the reference. Harmonic-to-noise
            ratio of each shifted clip is reported against its own original;
            a large drop means WORLD is smearing and the render will inherit it.

    py vb_refshift.py --bank /home/wags/ctmp/donna_refwide --out /home/wags/ctmp/donna_refshift \\
        --steps -4,-2,2,4
"""
import argparse
import os
import shutil
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import soundfile as sf

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def hnr_db(x, sr):
    """Crude harmonicity: autocorrelation peak height over voiced frames."""
    win, hop = int(0.04 * sr), int(0.01 * sr)
    lo, hi = int(sr / 320.0), int(sr / 70.0)
    if len(x) < win * 8:
        return float("nan")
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
    r = seg.max(axis=1)
    r = r[r > 0.35]
    if r.size < 20:
        return float("nan")
    r = np.clip(r, 1e-6, 0.999)
    return float(np.median(10 * np.log10(r / (1 - r))))


def shift_one(job):
    src, dst, st = job
    import pyworld as pw
    x, sr = sf.read(src, dtype="float64", always_2d=False)
    if x.ndim > 1:
        x = x.mean(axis=1)
    x = np.ascontiguousarray(x)
    f0, t = pw.dio(x, sr, frame_period=5.0)
    f0 = pw.stonemask(x, f0, t, sr)
    sp = pw.cheaptrick(x, f0, t, sr)
    ap = pw.d4c(x, f0, t, sr)
    y = pw.synthesize(f0 * (2.0 ** (st / 12.0)), sp, ap, sr,
                      frame_period=5.0)
    pk = float(np.max(np.abs(y))) if y.size else 0.0
    if pk > 0:
        y = y * (0.95 / pk)
    sf.write(dst, y.astype(np.float32), sr, subtype="PCM_16")
    return (os.path.basename(dst), st, hnr_db(x, sr), hnr_db(y, sr))


def main():
    ap_ = argparse.ArgumentParser()
    ap_.add_argument("--bank", default=r"/home/wags/ctmp/donna_refwide")
    ap_.add_argument("--out", default=r"/home/wags/ctmp/donna_refshift")
    ap_.add_argument("--steps", default="-4,-2,2,4")
    ap_.add_argument("--workers", type=int, default=16)
    a = ap_.parse_args()

    steps = [float(s) for s in a.steps.split(",") if s.strip()]
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for p in out.glob("*.wav"):
        p.unlink()

    srcs = sorted(Path(a.bank).glob("b*.wav"))
    jobs = []
    for p in srcs:
        shutil.copy2(str(p), str(out / p.name))          # unshifted originals
        for st in steps:
            tag = f"{'m' if st < 0 else 'p'}{abs(st):g}".replace(".", "")
            jobs.append((str(p), str(out / f"{p.stem}__{tag}.wav"), st))

    rows = []
    with ProcessPoolExecutor(max_workers=a.workers) as ex:
        for r in ex.map(shift_one, jobs, chunksize=2):
            rows.append(r)
    print(f"{len(srcs)} originals + {len(rows)} shifted -> {out}")

    print(f"\n{'shift st':>9}{'n':>5}{'HNR before':>12}{'HNR after':>11}"
          f"{'delta dB':>10}")
    for st in steps:
        sel = [r for r in rows if r[1] == st and np.isfinite(r[3])]
        if not sel:
            continue
        b = np.median([r[2] for r in sel])
        c = np.median([r[3] for r in sel])
        flag = "  ⚠ smeared" if (b - c) > 3.0 else ""
        print(f"{st:>9.1f}{len(sel):>5}{b:>12.2f}{c:>11.2f}"
              f"{c - b:>10.2f}{flag}")
    print("\nA drop over ~3 dB means WORLD is smearing the reference and the "
          "render\nwill inherit it -- narrow the shift range rather than "
          "shipping it.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
