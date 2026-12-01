#!/usr/bin/env python3
"""
Pass 2b — per-word pronunciation A/B: stacked spectrograms (0–4 kHz) + LPC
formant tracks (F1–F3) for the v4 original vs spfy SPR candidates, so vowel
quality is directly comparable. Prints median F1/F2 over voiced frames.

Run with the analysis venv:
    /home/wags/.venvs/speechify/bin/python pron_compare.py --preset randolph
    ...  pron_compare.py "v4=path1" "fix=path2" --out name
"""
import argparse

import numpy as np
from scipy.signal import lfilter
from scipy.linalg import solve_toeplitz

import config
import features as F

PROBE = config.DATA_DIR / "probe"

PRESETS = {
    "randolph": [
        ("v4 (tight)", PROBE / "v4_randolph_tight.wav"),
        ("spfy baseline (schwa)", PROBE / "rand_baseline.wav"),
        ("user SPR", PROBE / "rand_userSPR.wav"),
        ("ao .1rAn.2dclf", PROBE / "rand_ao_aefirst.wav"),
        ("ao .1ran.2dclf", PROBE / "rand_ao_aafirst.wav"),
        ("ow .1ran.2dolf", PROBE / "rand_ow_aafirst.wav"),
    ],
}


def lpc(x, order):
    r = np.correlate(x, x, "full")[len(x) - 1:]
    r = r[:order + 1].astype(float)
    if r[0] == 0:
        return np.zeros(order + 1)
    try:
        a = solve_toeplitz((r[:order], r[:order]), r[1:order + 1])
    except Exception:
        return np.zeros(order + 1)
    return np.concatenate(([1.0], -a))


def frame_formants(seg, sr, order):
    seg = lfilter([1.0, -0.97], 1.0, seg * np.hamming(len(seg)))
    a = lpc(seg, order)
    if not np.any(a):
        return []
    rts = np.roots(a)
    rts = rts[np.imag(rts) > 0.01]
    if len(rts) == 0:
        return []
    freqs = np.arctan2(np.imag(rts), np.real(rts)) * sr / (2 * np.pi)
    bw = -0.5 * (sr / (2 * np.pi)) * np.log(np.maximum(np.abs(rts), 1e-9))
    return sorted(f for f, b in zip(freqs, bw) if 90 < f < 4200 and b < 500)


def formant_track(x, sr):
    order = int(2 + sr / 1000)
    fl = int(0.025 * sr)
    hop = int(0.010 * sr)
    rms = F.short_time_rms(x, sr, frame_ms=25, hop_ms=10)
    thr = rms.max() * 0.15 if len(rms) else 0
    times, f123 = [], []
    for i in range(0, max(0, len(x) - fl), hop):
        fi = i // hop
        if fi < len(rms) and rms[fi] < thr:
            continue
        fmt = frame_formants(x[i:i + fl], sr, order)
        if len(fmt) >= 2:
            times.append((i + fl / 2) / sr)
            f123.append(fmt[:3] + [np.nan] * (3 - len(fmt[:3])))
    return np.array(times), np.array(f123) if f123 else np.zeros((0, 3))


def spectrogram(x, n_fft=512, hop=128):
    win = np.hanning(n_fft)
    n = 1 + max(0, (len(x) - n_fft) // hop)
    S = np.empty((n_fft // 2 + 1, n))
    for i in range(n):
        seg = x[i * hop:i * hop + n_fft]
        if len(seg) < n_fft:
            seg = np.pad(seg, (0, n_fft - len(seg)))
        S[:, i] = np.abs(np.fft.rfft(seg * win))
    return 20 * np.log10(S + 1e-6)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--preset", default="randolph")
    ap.add_argument("pairs", nargs="*")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    clips = ([(p.split("=", 1)[0], p.split("=", 1)[1]) for p in args.pairs]
             if args.pairs else PRESETS[args.preset])
    sr = config.ANALYSIS_SR
    name = args.out or args.preset

    fig, axes = plt.subplots(len(clips), 1, figsize=(12, 2.6 * len(clips)),
                             squeeze=False)
    print(f"{'clip':24} dur(ms)  medF1  medF2  (voiced)")
    for i, (label, path) in enumerate(clips):
        x, _ = F.load_mono(path, sr)
        x = F.energy_trim(x, sr)
        S = spectrogram(x)
        ax = axes[i][0]
        ax.imshow(S, origin="lower", aspect="auto", cmap="magma",
                  extent=[0, len(x) / sr, 0, sr / 2],
                  vmin=S.max() - 65, vmax=S.max())
        t, f = formant_track(x, sr)
        dolph_f2 = np.nan
        if len(t):
            for j, col in enumerate(("cyan", "lime", "white")):
                ax.scatter(t, f[:, j], s=6, c=col, edgecolors="none")
            mf1 = np.nanmedian(f[:, 0])
            mf2 = np.nanmedian(f[:, 1])
            dur = len(x) / sr
            win = (t >= 0.45 * dur) & (t <= 0.82 * dur)   # the 'dolph' vowel region
            if win.any():
                dolph_f2 = np.nanmin(f[win, 1])
        else:
            mf1 = mf2 = np.nan
        ax.set_ylim(0, 4000)
        ax.axvspan(0.45 * len(x) / sr, 0.82 * len(x) / sr, color="white", alpha=0.07)
        ax.set_ylabel(f"{label}\nHz", fontsize=8)
        print(f"{label:24} {1000*len(x)/sr:7.0f}  {mf1:5.0f}  {mf2:5.0f}  "
              f"dolphF2={dolph_f2:5.0f}")
    axes[-1][0].set_xlabel("time (s)  —  F1=cyan F2=green F3=white; shaded = dolph vowel")
    fig.suptitle(f"Pronunciation A/B: {name}  (0–4 kHz, LPC formants)")
    fig.tight_layout()
    config.PLOTS_DIR.mkdir(parents=True, exist_ok=True)
    out = config.PLOTS_DIR / f"pron_compare_{name}.png"
    fig.savefig(out, dpi=95)
    plt.close(fig)
    print(f"\nWrote {out}")


if __name__ == "__main__":
    main()
