#!/usr/bin/env python3
"""Plot a waveform + spectrogram, and flag REPEATED audio.

A concatenative voice that "stutters" is usually emitting the same material
twice: a unit run re-read, a duplicated span, or a boundary that backs up
instead of advancing. That is visible rather than arguable, so this draws the
signal and, underneath it, a self-similarity scan -- for each window, the best
match against a LATER window within a short lag. Repeats show as bright short
lags, which is exactly what a stutter is.

    python vb_wave.py <wav> [--out img.png]
"""
import argparse
import os
import sys
import wave

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def read_wav(p):
    with wave.open(p) as w:
        sr = w.getframerate()
        n = w.getnframes()
        x = np.frombuffer(w.readframes(n), dtype="<i2").astype(np.float64)
        if w.getnchannels() > 1:
            x = x.reshape(-1, w.getnchannels()).mean(axis=1)
    return x / 32768.0, sr


def repeats(x, sr, win_ms=40, hop_ms=10, max_lag_ms=700, thresh=0.90):
    """[(t_sec, lag_ms, score)] -- windows that recur soon after."""
    win, hop = int(sr * win_ms / 1000), int(sr * hop_ms / 1000)
    maxlag = int(max_lag_ms / hop_ms)
    frames = []
    for i in range(0, len(x) - win, hop):
        f = x[i:i + win]
        e = np.sqrt((f * f).mean())
        frames.append((f - f.mean(), e))
    out = []
    for i, (f, e) in enumerate(frames):
        if e < 0.005:
            continue
        na = np.sqrt((f * f).sum())
        if na < 1e-9:
            continue
        best = (0.0, 0)
        for j in range(i + 3, min(i + maxlag, len(frames))):
            g, e2 = frames[j]
            if e2 < 0.005:
                continue
            nb = np.sqrt((g * g).sum())
            if nb < 1e-9:
                continue
            c = float((f * g).sum() / (na * nb))
            if c > best[0]:
                best = (c, (j - i) * hop_ms)
        if best[0] >= thresh:
            out.append((i * hop / sr, best[1], best[0]))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("wav")
    ap.add_argument("--out", default=None)
    ap.add_argument("--thresh", type=float, default=0.90)
    ap.add_argument("--from", dest="t0", type=float, default=None)
    ap.add_argument("--to", dest="t1", type=float, default=None)
    ap.add_argument("--silence", action="store_true",
                    help="report abrupt low-energy gaps and their edge slopes")
    a = ap.parse_args()

    x, sr = read_wav(a.wav)
    if a.t0 is not None or a.t1 is not None:
        i0 = int((a.t0 or 0) * sr)
        i1 = int((a.t1 or len(x) / sr) * sr)
        x = x[i0:i1]
    dur = len(x) / sr
    print(f"{a.wav}\n  {len(x):,} samples @ {sr} Hz = {dur:.2f}s")

    if a.silence:
        # A natural pause tapers; an emitted-gap or truncation is vertical.
        # Measuring the EDGE gives which one this is.
        w = int(sr * 0.005)
        env = np.sqrt(np.convolve(x * x, np.ones(w) / w, mode="same"))
        q = np.percentile(env, 95)
        low = env < 0.03 * q
        runs, i = [], 0
        while i < len(low):
            if low[i]:
                j = i
                while j < len(low) and low[j]:
                    j += 1
                if (j - i) / sr > 0.008:
                    runs.append((i, j))
                i = j
            else:
                i += 1
        print(f"  {len(runs)} low-energy gaps (<3% of p95 envelope)")
        print(f"    {'start':>8s} {'ms':>6s} {'fall ms':>8s} {'rise ms':>8s}")
        for i, j in runs[:24]:
            # How long the envelope takes to cross 3%..50% on each side.
            hi = 0.5 * q
            k = i
            while k > 0 and env[k] < hi and i - k < sr // 10:
                k -= 1
            m = j
            while m < len(env) - 1 and env[m] < hi and m - j < sr // 10:
                m += 1
            print(f"    {i/sr:8.3f} {1000*(j-i)/sr:6.1f} "
                  f"{1000*(i-k)/sr:8.1f} {1000*(m-j)/sr:8.1f}")
        return 0

    rep = repeats(x, sr, thresh=a.thresh)
    print(f"  windows recurring within 700 ms at r>={a.thresh}: {len(rep)}")
    if rep:
        # Collapse to runs so one stutter is one report, not forty windows.
        runs, cur = [], [rep[0]]
        for r in rep[1:]:
            if r[0] - cur[-1][0] <= 0.05:
                cur.append(r)
            else:
                runs.append(cur)
                cur = [r]
        runs.append(cur)
        print(f"  -> {len(runs)} distinct events")
        for g in runs[:16]:
            t0, t1 = g[0][0], g[-1][0]
            lag = np.median([q[1] for q in g])
            sc = max(q[2] for q in g)
            print(f"    {t0:6.2f}s-{t1:6.2f}s  lag {lag:5.0f} ms  "
                  f"peak r={sc:.3f}")

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(2, 1, figsize=(18, 7), sharex=True,
                           gridspec_kw={"height_ratios": [1, 1.3]})
    t = np.arange(len(x)) / sr
    ax[0].plot(t, x, lw=0.4, color="#1f77b4")
    ax[0].set_ylabel("amplitude")
    ax[0].set_title(os.path.basename(a.wav))
    for g in ([] if not rep else runs):
        ax[0].axvspan(g[0][0], g[-1][0] + 0.04, color="red", alpha=0.25)
    ax[1].specgram(x, NFFT=256, Fs=sr, noverlap=192, cmap="magma")
    ax[1].set_ylabel("Hz")
    ax[1].set_xlabel("seconds")
    out = a.out or (os.path.splitext(a.wav)[0] + "_wave.png")
    fig.tight_layout()
    fig.savefig(out, dpi=110)
    print(f"  wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
