r"""Impose an ABSOLUTE F0 contour on a finished render, by TD-PSOLA.

Why absolute rather than a delta: our render already puts a 4-6 st peak on
the sentence-initial function word ("This") and then sawtooths. A hat needs
that early peak SUPPRESSED as much as it needs a peak added on the accented
syllable, so the tool measures the actual contour and warps it toward a
desired one, instead of adding a bump on top.

    ratio(t) = desired_f0(t) / actual_f0(t)      (smoothed, clamped)

Marks are detected the same way as gen_pitchmarks_real.py (F0-guided peak
picking on a ~900 Hz low-passed copy), so pitch is changed pitch-synchronously
and DURATION IS PRESERVED -- output marks advance along the same time axis,
only their spacing changes.

The desired contour is a hat:

    st |     ___/\
       |____/     \____
       +------------------- u (0..1 over the speech span)
         shelf  peak   fall

  python f0_contour_shape.py <in.wav> <out.wav>
         [--base 108] [--peak-at 0.35] [--peak 4.0]
         [--rise 0.12] [--fall 6.0] [--max-shift 4.0]
"""
from __future__ import annotations

import argparse
import sys
import wave
from pathlib import Path

import numpy as np
import pyworld as pw
from scipy.signal import butter, filtfilt

WIN = 160
VAD_DB = -34.0
LPF_HZ = 900.0
MIN_PERIOD, MAX_PERIOD = 20, 200
SEARCH_FRAC = 0.30


def read_wav(p):
    with wave.open(str(p), "rb") as w:
        sr = w.getframerate()
        x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    return x.astype(np.float64) / 32768.0, sr


def write_wav(p, x, sr):
    x = np.clip(x, -1.0, 1.0)
    with wave.open(str(p), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((x * 32767.0).astype("<i2").tobytes())


def speech_span(x):
    n = (len(x) // WIN) * WIN
    if n == 0:
        return 0, len(x)
    fr = x[:n].reshape(-1, WIN)
    rms = np.sqrt((fr ** 2).mean(axis=1) + 1e-12)
    db = 20 * np.log10(rms / rms.max())
    act = np.where(db > VAD_DB)[0]
    if act.size == 0:
        return 0, len(x)
    return act[0] * WIN, (act[-1] + 1) * WIN


def detect_marks(x, sr, f0):
    """Analysis marks across the whole signal (see gen_pitchmarks_real.py)."""
    n = x.size
    b, a = butter(4, min(0.99, LPF_HZ / (sr / 2.0)), btype="low")
    lp = filtfilt(b, a, x) if n > 64 else x

    def period_at(pos):
        fi = int(pos / (0.005 * sr))
        if 0 <= fi < f0.size and f0[fi] > 0:
            return sr / f0[fi]
        return sr / 118.0

    marks, pos = [], 0.0
    while pos < n:
        T = float(np.clip(period_at(int(pos)), MIN_PERIOD, MAX_PERIOD))
        fi = int(pos / (0.005 * sr))
        if 0 <= fi < f0.size and f0[fi] > 0:
            w = max(1, int(T * SEARCH_FRAC))
            lo, hi = max(0, int(pos) - w), min(n, int(pos) + w + 1)
            if hi > lo:
                cand = lo + int(np.argmax(lp[lo:hi]))
                if not (marks and cand - marks[-1] < MIN_PERIOD // 2):
                    pos = float(cand)
        m = int(pos)
        if not marks or m > marks[-1]:
            marks.append(m)
        pos += T
    return np.asarray(marks, dtype=np.int64)


def accent_contour(u, base, accents, width, decl, fall, predip):
    """Desired F0 in Hz at normalised span position u (array in 0..1).

    A single accent plus a linear ramp reads as monotone. Real intonation has
    an accent per prominent word, each downstepped from the last, riding a
    declining baseline, with a final lowering on the nuclear accent. So the
    contour is built as:

        baseline (declining)
      + one Gaussian bump per accent          <- movement between accents
      + a small valley just before each bump  <- the pre-accent dip
      + a final fall after the last accent    <- L-L%

    accents: list of (position 0..1, height in semitones), already downstepped
    by the caller.
    """
    st = decl * u                              # declining baseline
    for pos, height in accents:
        st = st + height * np.exp(-(((u - pos) / width) ** 2))
        if predip:
            st = st - predip * np.exp(
                -(((u - (pos - 1.6 * width)) / (width * 0.9)) ** 2))
    if accents:
        last = max(p for p, _ in accents)
        m = u > last
        if last < 1.0:
            st[m] = st[m] - fall * ((u[m] - last) / (1.0 - last)) ** 1.5
    return base * (2.0 ** (st / 12.0))


def parse_accents(spec):
    """"0.38:4.0,0.60:2.8" -> [(0.38, 4.0), (0.60, 2.8)]"""
    out = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        pos, _, height = part.partition(":")
        out.append((float(pos), float(height)))
    return out


def psola(x, sr, marks, ratio_at):
    """Pitch-scale by a time-varying ratio; duration preserved."""
    out = np.zeros(len(x) + MAX_PERIOD * 4)
    if marks.size < 3:
        return x
    periods = np.diff(marks)
    periods = np.concatenate([periods, periods[-1:]])
    t = float(marks[0])
    n = len(x)
    while t < n:
        j = int(np.searchsorted(marks, t))
        j = min(max(j, 0), marks.size - 1)
        if j > 0 and abs(marks[j - 1] - t) < abs(marks[j] - t):
            j -= 1
        T_in = float(np.clip(periods[j], MIN_PERIOD, MAX_PERIOD))
        r = float(ratio_at(t))
        L = int(T_in)
        a0, a1 = marks[j] - L, marks[j] + L
        if a0 < 0 or a1 > n or a1 - a0 < 4:
            t += T_in / r
            continue
        seg = x[a0:a1] * np.hanning(a1 - a0)
        o0 = int(t) - L
        if o0 < 0:
            t += T_in / r
            continue
        out[o0:o0 + (a1 - a0)] += seg
        t += T_in / r
    return out[:n]


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("inp", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--base", type=float, default=108.0,
                    help="Hz at the shelf (0 st); S4's median here is 111.7")
    ap.add_argument("--accents", default="0.38:4.0",
                    help='"pos:st,pos:st,..." one per accented syllable, '
                         'positions as a fraction of the speech span. Heights '
                         'should already be downstepped (each lower than the '
                         'last). Empty string = no accents.')
    ap.add_argument("--width", type=float, default=0.07,
                    help="accent bump width (Gaussian sigma) in span fraction")
    ap.add_argument("--decl", type=float, default=-2.0,
                    help="baseline declination in st across the whole span")
    ap.add_argument("--predip", type=float, default=0.0,
                    help="semitone valley just before each accent")
    ap.add_argument("--fall", type=float, default=6.0,
                    help="semitones of final lowering after the last accent")
    ap.add_argument("--max-shift", type=float, default=4.0,
                    help="clamp |ratio| to this many semitones")
    args = ap.parse_args()

    x, sr = read_wav(args.inp)
    f0, tt = pw.dio(x, sr, f0_floor=60.0, f0_ceil=350.0, frame_period=5.0)
    f0 = pw.stonemask(x, f0, tt, sr)
    marks = detect_marks(x, sr, f0)

    a, b = speech_span(x)
    span = max(1, b - a)

    # actual F0, interpolated across unvoiced so the ratio is defined everywhere
    idx = np.where(f0 > 0)[0]
    if idx.size < 5:
        print("not enough voiced frames", file=sys.stderr)
        return 1
    actual = np.interp(np.arange(f0.size), idx, f0[idx])

    u_frames = np.clip((np.arange(f0.size) * 0.005 * sr - a) / span, 0.0, 1.0)
    accents = parse_accents(args.accents)
    desired = accent_contour(u_frames, args.base, accents, args.width,
                             args.decl, args.fall, args.predip)

    ratio = desired / np.maximum(actual, 1e-6)
    lim = 2.0 ** (args.max_shift / 12.0)
    ratio = np.clip(ratio, 1.0 / lim, lim)
    # Smooth over ~50 ms so the warp does not wobble. Pad with EDGE values --
    # np.convolve(mode="same") zero-pads, which drags the first and last
    # frames toward ratio 0 and produced a -13.7 st cliff at both ends.
    k = 11
    ratio = np.convolve(np.pad(ratio, k // 2, mode="edge"),
                        np.ones(k) / k, mode="valid")

    def ratio_at(t):
        fi = int(t / (0.005 * sr))
        return ratio[min(max(fi, 0), ratio.size - 1)]

    y = psola(x, sr, marks, ratio_at)
    peak = float(np.abs(y).max())
    if peak > 0.99:
        y *= 0.99 / peak
    write_wav(args.out, y, sr)

    st_applied = 12 * np.log2(np.clip(ratio, 1e-6, None))
    acc_s = " ".join(f"{p:.2f}:{h:+.1f}" for p, h in accents) or "(none)"
    print(f"{args.inp.name} -> {args.out.name}: {len(x)/sr:.2f}s, "
          f"{marks.size} marks, shift {st_applied.min():+.2f}.."
          f"{st_applied.max():+.2f} st | accents {acc_s} "
          f"| base {args.base:.0f} Hz decl {args.decl:+.1f} "
          f"fall -{args.fall:.1f} predip {args.predip:.1f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
