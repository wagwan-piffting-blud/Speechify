"""Sub-60 Hz content of tom8 recordings: per recording, the peak of the < 60 Hz part (dBFS) and its energy re the
whole recording. Large values = rumble / breath humps that a unit cut can leave as a step.
  python lf_check.py"""
import numpy as np
from scipy import signal as sg

from build_vdb import vdb_layout
from demo_page import ASR, TOM8

_, _, ents = vdb_layout(ASR)
t8 = np.load(TOM8, mmap_mode="r")
st = [s // 2 for s, _ in ents]
en = st[1:] + [len(t8)]
bp = sg.butter(4, [5, 60], "bandpass", fs=8000, output="sos")
dc, pk, rel, sil = [], [], [], []
for s, e in zip(st, en):
    if e - s < 4000:
        continue
    x = np.asarray(t8[s:e], np.float64) / 32768
    dc.append(x.mean())
    l = sg.sosfiltfilt(bp, x - x.mean())
    pk.append(20 * np.log10(np.abs(l).max() + 1e-9))
    rel.append(10 * np.log10(np.mean(l ** 2) / (np.mean((x - x.mean()) ** 2) + 1e-20) + 1e-20))
    q = np.abs(x - np.median(x)) < 0.003
    sil.append(np.median(x[q]) if q.sum() > 400 else np.nan)
dc, pk, rel, sil = map(np.array, (dc, pk, rel, sil))
print(f"{len(pk)} recordings.")
print(f"DC (mean) x32768: p1 {np.percentile(dc, 1) * 32768:.0f}  p50 {np.median(dc) * 32768:.0f}  "
      f"p99 {np.percentile(dc, 99) * 32768:.0f}; |DC| > 300 (-40 dBFS): {np.mean(np.abs(dc) > 300 / 32768):.1%}")
print(f"silence baseline (median of near-flat samples) x32768: p1 {np.nanpercentile(sil, 1) * 32768:.0f}  "
      f"p50 {np.nanmedian(sil) * 32768:.0f}  p99 {np.nanpercentile(sil, 99) * 32768:.0f}")
print(f"5-60 Hz (DC removed) peak dBFS: p50 {np.median(pk):.1f}  p90 {np.percentile(pk, 90):.1f}  "
      f"p99 {np.percentile(pk, 99):.1f}; energy re recording p50 {np.median(rel):.1f} dB  p90 {np.percentile(rel, 90):.1f}")
