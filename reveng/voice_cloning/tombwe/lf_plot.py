"""One tom8 recording: full waveform, its 5-60 Hz part, and the long-term spectrum below 400 Hz.
  python lf_plot.py NAME OUT.png"""
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from scipy import signal as sg  # noqa: E402

from build_vdb import vdb_layout  # noqa: E402
from demo_page import ASR, TOM8  # noqa: E402

_, _, ents = vdb_layout(ASR)
t8 = np.load(TOM8, mmap_mode="r")
st = [s // 2 for s, _ in ents]
en = st[1:] + [len(t8)]
i = next(k for k, (_, nm) in enumerate(ents) if sys.argv[1].lower() in nm.lower())
x = np.asarray(t8[st[i]:en[i]], np.float64) / 32768
l = sg.sosfiltfilt(sg.butter(4, [5, 60], "bandpass", fs=8000, output="sos"), x - x.mean())
t = np.arange(len(x)) / 8000
fig, ax = plt.subplots(3, 1, figsize=(12, 7))
ax[0].plot(t, x, lw=0.4)
ax[0].plot(t, l, lw=1.0, color="tab:red")
ax[0].set_title(f"{ents[i][1]}: waveform (blue) and its 5-60 Hz part (red)", fontsize=9)
f, P = sg.welch(x, 8000, nperseg=8192)
m = f < 400
ax[1].semilogy(f[m], P[m])
ax[1].set_title("long-term spectrum < 400 Hz", fontsize=9)
z = slice(int(len(x) * 0.4), int(len(x) * 0.4) + 800)
ax[2].plot(t[z], x[z], lw=0.8)
ax[2].plot(t[z], l[z], lw=1.0, color="tab:red")
ax[2].set_title("100 ms zoom", fontsize=9)
fig.tight_layout()
fig.savefig(sys.argv[2], dpi=85)
