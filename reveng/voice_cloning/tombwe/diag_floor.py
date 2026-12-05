"""Noise floor in pauses: tom8 vs Nuance Tom (training target) vs a Tom-BWE output, with the floor's spectrum.
Pause frames = 20 ms frames below the 3rd energy percentile (digital zero excluded), level re median speech frame.
  python diag_floor.py [BWE_WAV ...]"""
import json
import sys
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy import signal as sg

from tb_paths import TOM8, WORK  # noqa: E402


def floor(x, sr, label):
    n = int(0.02 * sr)
    nf = len(x) // n
    fr = x[:nf * n].reshape(nf, n)
    e = (fr ** 2).mean(1)
    nz = e > 1e-12
    sp = e > np.percentile(e[nz], 60)
    q = nz & (e < np.percentile(e[nz], 3))
    f, P = sg.welch(fr[q].reshape(-1), sr, nperseg=256)
    _, Ps = sg.welch(fr[sp].reshape(-1), sr, nperseg=256)
    lvl = 10 * np.log10(e[q].mean() / np.median(e[sp]))
    bands = [(0, 500), (500, 2000), (2000, 4000), (4000, 8000)]
    txt = " ".join(f"{a // 1000 if a >= 1000 else a}-{b // 1000}k:{10 * np.log10(P[(f >= a) & (f < b)].mean() / Ps[(f >= a) & (f < b)].mean()):+.0f}"
                   for a, b in bands if b <= sr / 2)
    print(f"{label:28s} pause floor {lvl:+6.1f} dB re speech | per band, floor re speech in that band: {txt}")


t8 = np.load(TOM8, mmap_mode="r")
floor(np.asarray(t8[:8000 * 1800], np.float64) / 32768, 8000, "tom8 (first 30 min)")
sp = json.load(open(WORK / "tombwe" / "data" / "spans.json"))
hr = np.memmap(WORK / "tombwe" / "data" / "hr16.f32", np.float32, "r")
floor(np.asarray(hr[:16000 * 1800], np.float64), 16000, "Nuance target (30 min)")
for p in sys.argv[1:]:
    x, sr = sf.read(p, dtype="float64")
    floor(x, sr, Path(p).name[:28])
