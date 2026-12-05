"""What is in the pauses of an spfy_ab page: per arm, the longest internal low-energy stretch (sentence pause) of each
multi-sentence render, its level per band in dBFS, and the same for 100 ms of the speech around it.
  python pause_check.py PAGE_DIR"""
import sys
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy import signal as sg

d = Path(sys.argv[1])
BANDS = [(0, 500), (500, 4000), (4000, 8000)]


def band_db(x, sr):
    f, P = sg.welch(x, sr, nperseg=min(512, len(x)))
    return [10 * np.log10(P[(f >= a) & (f < b)].sum() * (f[1] - f[0]) + 1e-20) for a, b in BANDS if b <= sr / 2]


for k in ("s3", "s4"):
    ref, sr = sf.read(d / f"{k}_H8.wav", dtype="float64")
    n = int(0.01 * sr)
    e = np.array([np.mean(ref[i:i + n] ** 2) for i in range(0, len(ref) - n, n)])
    low = e < np.max(e) * 10 ** (-45 / 10)
    best, cur, start = (0, 0), 0, 0
    for i, v in enumerate(low):
        if v:
            if cur == 0:
                start = i
            cur += 1
            if cur > best[1] - best[0] and start > 20 and i < len(low) - 20:
                best = (start, i + 1)
        else:
            cur = 0
    a, b = best[0] * n, best[1] * n
    print(f"{k}: pause {a / sr:.2f}-{b / sr:.2f} s ({(b - a) / sr * 1000:.0f} ms)")
    for f in sorted(d.glob(f"{k}_*.wav")):
        x, sr2 = sf.read(f, dtype="float64")
        s = slice(int(a * sr2 / sr) + int(0.02 * sr2), int(b * sr2 / sr) - int(0.02 * sr2))
        pz = band_db(x[s], sr2)
        print(f"   {f.stem.split('_', 1)[1]:9s} pause dBFS  " +
              "  ".join(f"{lo}-{hi}: {v:6.1f}" for (lo, hi), v in zip(BANDS, pz)) +
              f"   peak in pause {20 * np.log10(np.abs(x[s]).max() + 1e-12):6.1f}")
