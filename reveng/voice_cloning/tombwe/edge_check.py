"""(1) 5 ms high-band / low-band levels of each arm around a spot in an spfy_ab render.
(2) Recording ends across a built vdb vs AudioSR: 4-8 kHz level of the last 10 ms and first 10 ms re the 100 ms
next to them (a burst at the edges = the SBR stage wrapping around).
  python edge_check.py PAGE_DIR STEM START_S END_S VDB"""
import sys
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy import signal as sg

from build_vdb import vdb_layout
from demo_page import ASR

d, stem, a, b, vdb = Path(sys.argv[1]), sys.argv[2], float(sys.argv[3]), float(sys.argv[4]), sys.argv[5]
hp = sg.firwin(127, 4000, fs=16000, pass_zero=False)
lp = sg.firwin(127, 4000, fs=16000)
arms = {}
for f in sorted(d.glob(f"{stem}_*.wav")):
    x, sr = sf.read(f, dtype="float64")
    if sr != 16000:
        continue
    s = slice(int(a * sr), int(b * sr))
    n = int(0.005 * sr)
    h, l = sg.oaconvolve(x, hp, "same")[s], sg.oaconvolve(x, lp, "same")[s]
    m = len(h) // n
    arms[f.stem.split("_", 1)[1]] = (10 * np.log10((h[:m * n].reshape(m, n) ** 2).mean(1) + 1e-20),
                                     10 * np.log10((l[:m * n].reshape(m, n) ** 2).mean(1) + 1e-20))
print("t(ms) " + " ".join(f"{k[:10]:>10s}HB {k[:6]:>6s}LB" for k in arms))
for i in range(len(next(iter(arms.values()))[0])):
    print(f"{i * 5:5d} " + " ".join(f"{v[0][i]:12.1f} {v[1][i]:8.1f}" for v in arms.values()))


def edges(path):
    d0, dsize, ents = vdb_layout(path)
    raw = np.memmap(path, np.uint8, "r", offset=d0, shape=(dsize,))
    st = [s for s, _ in ents]
    en = st[1:] + [dsize // 2]
    out_e, out_s = [], []
    for i in np.random.default_rng(2).choice(len(ents), 600, replace=False):
        s, e = st[i], en[i]
        if e - s < 4000:
            continue
        x = (np.asarray(raw[2 * s:2 * e]) ^ np.uint8(0xCE)).view("<i2").astype(np.float64)
        h = sg.oaconvolve(x, hp, "same")
        lv = lambda z: 10 * np.log10(np.mean(z ** 2) + 1e-9)  # noqa: E731
        out_e.append(lv(h[-160:]) - lv(h[-1760:-160]))
        out_s.append(lv(h[:160]) - lv(h[160:1760]))
    return np.array(out_s), np.array(out_e)


for lab, p in (("AudioSR", ASR), (Path(vdb).name, vdb)):
    s_, e_ = edges(p)
    print(f"{lab:24s} recording START 10 ms re next 100 ms: p50 {np.median(s_):+5.1f} p90 {np.percentile(s_, 90):+5.1f} dB"
          f" | END: p50 {np.median(e_):+5.1f} p90 {np.percentile(e_, 90):+5.1f} dB")
