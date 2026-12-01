"""F0 contours (semitones re 100 Hz, every 50 ms, voiced frames only) of several WAVs side by side, each trimmed to
its speech (leading/trailing silence removed) and time-normalised to N columns.
  python f0_cmp.py LABEL=WAV [LABEL=WAV ...] [--cols 24]"""
import sys

import numpy as np
import parselmouth


def contour(path, cols):
    snd = parselmouth.Sound(path)
    x = snd.values[0]
    sr = snd.sampling_frequency
    e = np.abs(x)
    thr = 0.02 * e.max()
    idx = np.nonzero(e > thr)[0]
    a, b = idx[0] / sr, idx[-1] / sr
    pitch = snd.to_pitch_ac(time_step=0.01, pitch_floor=50, pitch_ceiling=300)
    t = pitch.xs()
    f = pitch.selected_array["frequency"]
    keep = (t >= a) & (t <= b)
    t, f = t[keep], f[keep]
    out = []
    edges = np.linspace(a, b, cols + 1)
    for i in range(cols):
        m = (t >= edges[i]) & (t < edges[i + 1]) & (f > 0)
        out.append(12 * np.log2(np.median(f[m]) / 100.0) if m.any() else np.nan)
    return np.array(out), b - a


def main():
    cols = int(sys.argv[sys.argv.index("--cols") + 1]) if "--cols" in sys.argv else 24
    rows = [a.split("=", 1) for a in sys.argv[1:] if "=" in a]
    print(f"{'':12s} {'dur':>5s}  " + " ".join(f"{i:>4d}" for i in range(cols)))
    for lb, p in rows:
        c, d = contour(p, cols)
        print(f"{lb:12s} {d:5.2f}  " + " ".join("   ." if np.isnan(v) else f"{v:4.1f}" for v in c))


if __name__ == "__main__":
    main()
