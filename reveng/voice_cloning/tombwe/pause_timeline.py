"""10 ms 4-8 kHz level (dBFS) across a pause, per arm, plus the low band of the first arm.
  python pause_timeline.py WAV_A WAV_B ... START_S END_S"""
import sys

import numpy as np
import soundfile as sf
from scipy import signal as sg

files, a, b = sys.argv[1:-2], float(sys.argv[-2]), float(sys.argv[-1])
hp = sg.firwin(255, 4000, fs=16000, pass_zero=False)
lp = sg.firwin(255, 4000, fs=16000)
rows = {}
for f in files:
    x, sr = sf.read(f, dtype="float64")
    h = sg.oaconvolve(x, hp, "same")
    n = int(0.01 * sr)
    seg = h[int(a * sr):int(b * sr)]
    m = len(seg) // n
    rows[f.split("\\")[-1].split("_", 1)[1][:-4]] = 10 * np.log10((seg[:m * n].reshape(m, n) ** 2).mean(1) + 1e-20)
    if len(rows) == 1:
        lo = sg.oaconvolve(x, lp, "same")[int(a * sr):int(b * sr)]
        rows["(low band)"] = 10 * np.log10((lo[:m * n].reshape(m, n) ** 2).mean(1) + 1e-20)
print("t(ms) " + " ".join(f"{k[:13]:>13s}" for k in rows))
for i in range(len(next(iter(rows.values())))):
    print(f"{i * 10:5d} " + " ".join(f"{v[i]:13.1f}" for v in rows.values()))
