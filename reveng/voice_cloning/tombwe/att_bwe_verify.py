"""Checks a converted AT&T Tom archive against its source: identical size and record table; per record (sample of 600,
split tomfrag / render) the 0.3-3.4 kHz NCC old vs new, and the 4-8 kHz level re 0.5-1 kHz before and after.
  python att_bwe_verify.py OLD_DBPCMBEC NEW_DBPCMBEC"""
import os
import sys
from pathlib import Path

import numpy as np
from scipy import signal as sg

os.environ.setdefault("ATTTOMMARA_SPFY_BASE", str(Path.home() / "Documents" / "Speechify"))
R = Path.home() / "Documents" / "ATTTomMara"
for p in ("", "lib", "lib/spfy", "tools", "build/stage"):
    sys.path.insert(0, str(R / p))
import repo_paths  # noqa: E402,F401
from arch_hpf import decode  # noqa: E402
from pau_clean import entries  # noqa: E402

a = np.fromfile(sys.argv[1], np.uint8)
b = np.fromfile(sys.argv[2], np.uint8)
ea, eb = entries(a), entries(b)
first = ea[0][1]
print(f"size {len(b):,} vs {len(a):,}: {'same' if len(a) == len(b) else 'DIFFERENT'}; record table ({len(ea)} records, "
      f"first {first:#x} bytes) identical: {ea == eb and np.array_equal(a[:first], b[:first])}")
bp = sg.firwin(511, [300, 3400], fs=16000, pass_zero=False)
res = {"tomfrag": [], "render": []}
rng = np.random.default_rng(0)
for i in rng.choice(len(ea), 600, replace=False):
    nm, s, e = ea[i]
    i1 = e - ((e - s) % 2)
    if i1 - s < 2 * 8000:
        continue
    x, y = decode(a[s:i1]).astype(np.float64), decode(b[s:i1]).astype(np.float64)
    p, q = sg.fftconvolve(x, bp, "same"), sg.fftconvolve(y, bp, "same")
    ncc = np.dot(p, q) / np.sqrt(np.dot(p, p) * np.dot(q, q) + 1e-9)
    lv = []
    for z in (x, y):
        f, P = sg.welch(z, 16000, nperseg=512)
        lv.append(10 * np.log10(P[f >= 4000].mean() / P[(f >= 500) & (f < 1000)].mean()))
    res["tomfrag" if nm.startswith("tomfrag_") else "render"].append((ncc, lv[0], lv[1], np.abs(y).max()))
for k, v in res.items():
    v = np.array(v)
    print(f"{k:8s} n={len(v):3d}  low band NCC old/new p50 {np.median(v[:, 0]):.5f} p1 {np.percentile(v[:, 0], 1):.5f} | "
          f"4-8 kHz re 0.5-1 kHz: old p50 {np.median(v[:, 1]):+.1f} dB -> new {np.median(v[:, 2]):+.1f} dB | "
          f"peak max {v[:, 3].max():.0f}")
