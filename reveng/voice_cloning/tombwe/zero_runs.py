"""Runs of exact digital zero (>= 2 ms) inside each render of an spfy_ab page: where and how long.
  python zero_runs.py PAGE_DIR"""
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

for f in sorted(Path(sys.argv[1]).glob("s*_*.wav")):
    x, sr = sf.read(f, dtype="int16")
    z = np.concatenate([[0], (x == 0).astype(np.int8), [0]])
    d = np.diff(z)
    st, en = np.flatnonzero(d == 1), np.flatnonzero(d == -1)
    runs = [(s / sr, (e - s) / sr * 1000) for s, e in zip(st, en)
            if (e - s) >= 0.002 * sr and s > 0.05 * sr and e < len(x) - 0.05 * sr]
    print(f"{f.stem:20s} " + ("  ".join(f"@{t:.3f}s {ms:.1f}ms" for t, ms in runs) or "-"))
