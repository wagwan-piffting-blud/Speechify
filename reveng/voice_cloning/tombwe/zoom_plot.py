"""Sample-level plot of a short window: full waveform and its >4 kHz part, one row per arm.
  python zoom_plot.py OUT.png START_S END_S WAV [WAV ...]"""
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import soundfile as sf  # noqa: E402
from scipy import signal as sg  # noqa: E402

out, a, b, files = sys.argv[1], float(sys.argv[2]), float(sys.argv[3]), sys.argv[4:]
hp = sg.firwin(127, 4000, fs=16000, pass_zero=False)
fig, axs = plt.subplots(len(files), 2, figsize=(14, 2.2 * len(files)), sharex=True)
for row, f in zip(axs, files):
    x, sr = sf.read(f, dtype="float64")
    s = slice(int(a * sr), int(b * sr))
    t = np.arange(len(x))[s] / sr
    row[0].plot(t, x[s], lw=0.6)
    row[0].set_ylim(-0.12, 0.12)
    row[0].set_title(f.split("\\")[-1] + " (full)", fontsize=8)
    row[1].plot(t, sg.oaconvolve(x, hp, "same")[s], lw=0.6, color="tab:red")
    row[1].set_ylim(-0.02, 0.02)
    row[1].set_title("> 4 kHz", fontsize=8)
fig.tight_layout()
fig.savefig(out, dpi=90)
