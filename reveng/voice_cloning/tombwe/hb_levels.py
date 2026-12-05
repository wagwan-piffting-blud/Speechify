"""Where do pause frames and speech frames sit in the added 4-8 kHz band? 20 ms frames of 400 random recordings of a
built vdb, HB level (dBFS) split by low-band (0.1-4 kHz) level class; weak fricatives = quiet low band, HB > LB.
  python hb_levels.py VDB"""
import sys

import numpy as np
from scipy import signal as sg

from build_vdb import vdb_layout

d0, dsize, ents = vdb_layout(sys.argv[1])
raw = np.memmap(sys.argv[1], np.uint8, "r", offset=d0, shape=(dsize,))
starts = [s for s, _ in ents]
ends = starts[1:] + [dsize // 2]
hp = sg.firwin(255, 4000, fs=16000, pass_zero=False)
bp = sg.firwin(255, [100, 4000], fs=16000, pass_zero=False)
rng = np.random.default_rng(1)
H, L = [], []
for i in rng.choice(len(ents), 400, replace=False):
    s, e = starts[i], ends[i]
    if e - s < 3200:
        continue
    x = (np.asarray(raw[2 * s:2 * e]) ^ np.uint8(0xCE)).view("<i2").astype(np.float64) / 32768
    hb, lb = sg.oaconvolve(x, hp, "same"), sg.oaconvolve(x, bp, "same")
    n = 320
    m = len(x) // n
    H.append(10 * np.log10((hb[:m * n].reshape(m, n) ** 2).mean(1) + 1e-20))
    L.append(10 * np.log10((lb[:m * n].reshape(m, n) ** 2).mean(1) + 1e-20))
H, L = np.concatenate(H), np.concatenate(L)
for name, m in (("pause (LB < -60)", L < -60), ("weak (-60..-40)", (L >= -60) & (L < -40)),
                ("speech (LB >= -40)", L >= -40), ("fricative-like (HB > LB - 6)", (H > L - 6) & (L < -40))):
    v = H[m]
    print(f"{name:30s} n={m.sum():6d}  HB dBFS p5 {np.percentile(v, 5):6.1f}  p25 {np.percentile(v, 25):6.1f}  "
          f"p50 {np.median(v):6.1f}  p75 {np.percentile(v, 75):6.1f}  p95 {np.percentile(v, 95):6.1f}")
