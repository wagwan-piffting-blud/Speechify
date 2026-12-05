"""Checks a built tom16.vdb against the AudioSR tom16.vdb it replaces: identical header/indx and size, peak and
full-scale count, low band (0.3-3.4 kHz) vs tom8 x2 over 200 random recordings, and the 4-8 kHz level re 0.5-1 kHz.
  python verify_vdb.py NEW.vdb"""
import sys
from pathlib import Path

import numpy as np
from scipy import signal as sg

from build_vdb import vdb_layout
from demo_page import ASR, TOM8

new = Path(sys.argv[1])
d0, dsize, ents = vdb_layout(ASR)
a = np.fromfile(ASR, np.uint8)
b = np.fromfile(new, np.uint8)
print(f"size {len(b):,} vs AudioSR {len(a):,}: {'same' if len(a) == len(b) else 'DIFFERENT'}; "
      f"header+indx (first {d0:#x} bytes) identical: {np.array_equal(a[:d0], b[:d0])}")
x = (b[d0:d0 + dsize] ^ np.uint8(0xCE)).view("<i2").astype(np.float64)
xa = (a[d0:d0 + dsize] ^ np.uint8(0xCE)).view("<i2").astype(np.float64)
print(f"peak {np.abs(x).max():.0f}; samples at |x| >= 32767: {int(np.sum(np.abs(x) >= 32767))}")
t8 = np.load(TOM8, mmap_mode="r")
starts = [s for s, _ in ents]
ends = starts[1:] + [len(x)]
bp = sg.firwin(511, [300, 3400], fs=16000, pass_zero=False)
rng = np.random.default_rng(0)
ncc, hb_new, hb_asr = [], [], []
for i in rng.choice(len(ents), 200, replace=False):
    s, e = starts[i], ends[i]
    if e - s < 8000:
        continue
    up = sg.resample_poly(np.asarray(t8[s // 2:(e + 1) // 2], np.float64), 2, 1)[:e - s]
    p = sg.fftconvolve(x[s:e], bp, "same")
    q = sg.fftconvolve(up, bp, "same")
    ncc.append(np.dot(p, q) / np.sqrt(np.dot(p, p) * np.dot(q, q) + 1e-9))
    for arr, acc in ((x[s:e], hb_new), (xa[s:e], hb_asr)):
        f, P = sg.welch(arr, 16000, nperseg=512)
        acc.append(10 * np.log10(P[f >= 4000].mean() / P[(f >= 500) & (f < 1000)].mean()))
print(f"low band vs tom8 x2 (n={len(ncc)}): NCC p50 {np.median(ncc):.5f}  p1 {np.percentile(ncc, 1):.5f}")
print(f"4-8 kHz level re 0.5-1 kHz: new p50 {np.median(hb_new):+.1f} dB   AudioSR p50 {np.median(hb_asr):+.1f} dB")
