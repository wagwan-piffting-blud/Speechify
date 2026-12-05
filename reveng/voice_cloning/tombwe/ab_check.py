"""Per sentence of an spfy_ab page: sample rate and length per arm, and whether each 16 kHz arm differs from the first.
  python ab_check.py PAGE_DIR"""
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
import soundfile as sf

d = Path(sys.argv[1])
rows = defaultdict(dict)
for f in sorted(d.glob("s*_*.wav")):
    k, lab = f.stem.split("_", 1)
    rows[k][lab] = sf.read(f, dtype="float64")
for k, arms in rows.items():
    labs = [l for l in arms if l != "8k"]
    ref = arms[labs[0]][0]
    parts = [f"8k {arms['8k'][1]} Hz {len(arms['8k'][0]) / arms['8k'][1]:.2f} s"]
    for l in labs:
        x, sr = arms[l]
        n = min(len(x), len(ref))
        diff = 20 * np.log10(np.sqrt(np.mean((x[:n] - ref[:n]) ** 2)) / (np.sqrt(np.mean(ref[:n] ** 2)) + 1e-12) + 1e-12)
        parts.append(f"{l} {sr} Hz {len(x) / sr:.2f} s (vs {labs[0]}: {diff:+.1f} dB)")
    print(f"{k}: " + " | ".join(parts))
