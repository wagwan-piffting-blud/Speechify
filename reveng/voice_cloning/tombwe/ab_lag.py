"""Per 50 ms window of two renders: best 0.3-3.4 kHz NCC within +-LAG samples and the lag it needs. High NCC at small
lags = same audio with shifted joins; low NCC = different audio.
  python ab_lag.py PAGE_DIR LAB_A LAB_B [LAG=160]"""
import sys
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy import signal as sg

d, la, lb = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
LAG = int(sys.argv[4]) if len(sys.argv) > 4 else 160
bp = sg.firwin(255, [300, 3400], fs=16000, pass_zero=False)
for fa in sorted(d.glob(f"u*_{la}.wav")):
    x, _ = sf.read(fa, dtype="float64")
    y, _ = sf.read(fa.with_name(fa.name.replace(f"_{la}.", f"_{lb}.")), dtype="float64")
    x, y = sg.oaconvolve(x, bp, "same"), sg.oaconvolve(y, bp, "same")
    W = 800
    best, lags = [], []
    for s in range(LAG, len(x) - W - LAG, W):
        a = x[s:s + W]
        if np.sqrt(np.mean(a ** 2)) < 1e-3:
            continue
        cc = [np.dot(a, y[s + l:s + l + W]) / np.sqrt(np.dot(a, a) * np.dot(y[s + l:s + l + W], y[s + l:s + l + W]) + 1e-12)
              for l in range(-LAG, LAG + 1, 2)]
        k = int(np.argmax(cc))
        best.append(cc[k])
        lags.append(-LAG + 2 * k)
    best, lags = np.array(best), np.array(lags)
    print(f"{fa.name[:3]}  windows {len(best):3d}  best NCC p10 {np.percentile(best, 10):.3f} p50 {np.median(best):.3f}  "
          f"at lag 0: {np.mean(lags == 0):.0%}  |lag| p90 {np.percentile(np.abs(lags), 90):.0f}")
