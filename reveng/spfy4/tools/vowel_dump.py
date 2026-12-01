#!/usr/bin/env python3
"""Print per-frame LPC formants (F1/F2/F3) + RMS for one clip, so the vowel
sequence in a word can be read directly. Analysis venv.

    /home/wags/.venvs/speechify/bin/python vowel_dump.py <wav>
"""
import sys

import numpy as np

import config
import features as F
import pron_compare as PC


def main():
    path = sys.argv[1]
    sr = config.ANALYSIS_SR
    x, _ = F.load_mono(path, sr)
    x = F.energy_trim(x, sr)
    order = int(2 + sr / 1000)
    fl = int(0.025 * sr)
    hop = int(0.010 * sr)
    rms = F.short_time_rms(x, sr, frame_ms=25, hop_ms=10)
    peak = rms.max() if len(rms) else 1.0
    print(f"{path}  dur={1000*len(x)/sr:.0f}ms")
    print(f"{'t(ms)':>6} {'rms%':>5} {'F1':>5} {'F2':>5} {'F3':>5}")
    for i in range(0, max(0, len(x) - fl), hop):
        fi = i // hop
        r = rms[fi] / peak if fi < len(rms) else 0
        if r < 0.12:
            continue
        fmt = PC.frame_formants(x[i:i + fl], sr, order)
        f = [f"{fmt[k]:5.0f}" if k < len(fmt) else "    -" for k in range(3)]
        print(f"{1000*(i+fl/2)/sr:6.0f} {100*r:5.0f} {f[0]} {f[1]} {f[2]}")


if __name__ == "__main__":
    main()
