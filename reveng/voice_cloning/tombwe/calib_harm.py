"""Scale for harm_prior: median over voiced training segments of rms(target > 4.2 kHz) / rms(seed > 4.2 kHz), and how
harmonic the seed is (voiced flatness 4.2-7 kHz) next to the clean target.
  python calib_harm.py"""
import json

import numpy as np
from scipy import signal as sg

from degrade import _HP, degrade
from indomain_page import WORK, flatness

d = WORK / "tombwe" / "data"
hr = np.memmap(d / "hr16.f32", np.float32, "r")
sp = json.load(open(d / "spans.json"))
fir = np.load(d / "eq_fir.npy")
gain = json.load(open(d / "level.json"))["gain"]
rng = np.random.default_rng(3)
ratios, f_seed, f_tgt = [], [], []
for i in rng.choice(len(sp["train"]), 150, replace=False):
    a, b = sp["train"][i]
    x = np.asarray(hr[a:a + 16000 * 4], np.float64) * gain
    lr = degrade(x, fir, 1.0, 16000)
    seed = sg.oaconvolve(np.abs(lr), _HP, mode="same")
    tgt = sg.oaconvolve(x, _HP, mode="same")
    if np.sqrt(np.mean(x ** 2)) < 0.01:
        continue
    ratios.append(np.sqrt(np.mean(tgt ** 2)) / np.sqrt(np.mean(seed ** 2)))
    f_seed.append(flatness(lr + seed, lo=4200, hi=7000))
    f_tgt.append(flatness(x, lo=4200, hi=7000))
print(f"scale median {np.median(ratios):.4f} (p10 {np.percentile(ratios, 10):.4f}, p90 {np.percentile(ratios, 90):.4f}); "
      f"n={len(ratios)}")
print(f"voiced flatness 4.2-7 kHz: seed {np.median(f_seed):.3f}  clean target {np.median(f_tgt):.3f}")
