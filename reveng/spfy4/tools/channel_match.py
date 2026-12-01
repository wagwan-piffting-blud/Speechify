#!/usr/bin/env python3
"""
Pass 2b — channel/timbre match: make spfy SOUND like the v4 NWR recordings.

Pass-2b diagnosis: the dominant "sounds way different" is timbre, not phonemes —
spfy is boomy (speech-band centroid ~473 Hz, huge sub-200 Hz energy + a 4 kHz
band cap) while the v4 NWR clips are mid-forward/bright (~976 Hz), from the FM
broadcast EQ plus an spfy low-frequency artifact. This derives the EQ that maps
spfy's average speech spectrum onto v4's (high-pass + presence boost), applies it
to the spfy renders -> data/spfy_v4ch/<slug>.wav for A/B listening, verifies the
matched centroid lands near v4, and plots before/after LTAS.

Run with the analysis venv:
    /home/wags/.venvs/speechify/bin/python channel_match.py
"""
import sqlite3

import numpy as np
import soundfile as sf
from scipy.signal import firwin2, fftconvolve

import config
import features as F

SPFY_DIR = config.DATA_DIR / "spfy"
OUT_DIR = config.DATA_DIR / "spfy_v4ch"
NF = 512


def speech_ltas(paths, sr, max_clips=400):
    acc = np.zeros(NF // 2 + 1)
    win = np.hanning(NF)
    used = 0
    for p in paths[:max_clips]:
        try:
            x, _ = F.load_mono(p, sr)
        except Exception:
            continue
        x = F.energy_trim(x, sr)
        if len(x) < NF * 4:
            continue
        hop = NF // 2
        n = 1 + (len(x) - NF) // hop
        P = np.array([np.abs(np.fft.rfft(x[i * hop:i * hop + NF] * win)) ** 2
                      for i in range(n)])
        e = P.sum(1)
        sp = P[e > np.median(e) * 1.5]
        if len(sp):
            m = sp.mean(0)
            acc += m / (m.sum() or 1.0)
            used += 1
    return acc / max(used, 1)


def centroid(power, fr, fmax=4000):
    m = fr < fmax
    return (fr[m] * power[m]).sum() / power[m].sum()


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", nargs=2, metavar=("IN", "OUT"),
                    help="apply the derived NWR-channel EQ to one clip and exit")
    args = ap.parse_args()
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    sr = config.ANALYSIS_SR
    fr = np.fft.rfftfreq(NF, 1 / sr)

    con = sqlite3.connect(config.DB_PATH)
    slugs = [s for (s,) in con.execute("SELECT slug FROM targets WHERE kind='cue'")]
    spfy_paths = [str(SPFY_DIR / f"{s}.wav") for s in slugs]
    ref_paths = [p for (p,) in con.execute(
        "SELECT out_path FROM ref_clips WHERE kept=1 AND out_path IS NOT NULL")]
    con.close()

    S = speech_ltas(spfy_paths, sr)
    R = speech_ltas(ref_paths, sr)

    # EQ gain (linear amplitude) = sqrt(v4_power / spfy_power), only where spfy
    # actually has energy (<4 kHz); clamp so the near-silent band edge / noise
    # doesn't blow up; smooth in log domain.
    eps = S.max() * 1e-4
    gain = np.sqrt((R + eps) / (S + eps))
    gain[fr >= 4100] = gain[fr < 4100][-1]           # hold past spfy's band cap
    gain_db = np.clip(20 * np.log10(gain + 1e-9), -18, 18)
    # smooth
    k = 5
    gain_db = np.convolve(gain_db, np.ones(k) / k, mode="same")
    gain = 10 ** (gain_db / 20)

    # design a linear-phase FIR from the magnitude response
    freqs = fr / (sr / 2)
    freqs[0], freqs[-1] = 0.0, 1.0
    taps = firwin2(257, freqs, gain)

    # --apply IN OUT: put one clip through the derived NWR-channel EQ and exit.
    if args.apply:
        x, _ = F.load_mono(args.apply[0], sr)
        y = fftconvolve(x, taps, mode="same")
        y = 0.95 * y / (np.abs(y).max() or 1.0)
        sf.write(args.apply[1], y.astype(np.float32), sr, subtype="PCM_16")
        print(f"applied NWR channel EQ -> {args.apply[1]}")
        return

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    matched_paths = []
    for s in slugs:
        x, _ = F.load_mono(SPFY_DIR / f"{s}.wav", sr)
        y = fftconvolve(x, taps, mode="same")
        peak = np.abs(y).max() or 1.0
        y = 0.95 * y / peak
        out = OUT_DIR / f"{s}.wav"
        sf.write(out, y.astype(np.float32), sr, subtype="PCM_16")
        matched_paths.append(str(out))

    M = speech_ltas(matched_paths, sr)
    print(f"speech-band centroid:  spfy={centroid(S, fr):.0f}Hz  "
          f"spfy+EQ={centroid(M, fr):.0f}Hz  v4={centroid(R, fr):.0f}Hz")

    def norm_db(p):
        c = (fr >= 300) & (fr <= 1000)
        d = 10 * np.log10(p + 1e-12)
        return d - d[c].mean()
    fig, ax = plt.subplots(figsize=(11, 6))
    ax.plot(fr, norm_db(S), color="tab:red", lw=1.5, label="spfy (raw)")
    ax.plot(fr, norm_db(M), color="tab:green", lw=2, label="spfy + v4 channel EQ")
    ax.plot(fr, norm_db(R), color="tab:blue", lw=2, label="Speechify-4 / NWR")
    ax.set_xlim(0, 4000)
    ax.set_xlabel("frequency (Hz)")
    ax.set_ylabel("speech LTAS (dB, aligned 300–1000 Hz)")
    ax.set_title("Channel match: spfy raw vs spfy+EQ vs Speechify-4")
    ax.grid(alpha=0.3)
    ax.legend()
    fig.tight_layout()
    config.PLOTS_DIR.mkdir(parents=True, exist_ok=True)
    fig.savefig(config.PLOTS_DIR / "channel_match.png", dpi=95)
    plt.close(fig)
    print(f"Matched WAVs -> {OUT_DIR}")
    print(f"Plot -> {config.PLOTS_DIR / 'channel_match.png'}")


if __name__ == "__main__":
    main()
