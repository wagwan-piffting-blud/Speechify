#!/usr/bin/env python3
"""
Pass 2b — broadcast-channel characterization (spfy vs Speechify-4/NWR).

A phone recognizer that nails clean spfy audio produces garbage on the v4 NWR
broadcast clips, so the broadcast channel (band-limit + noise + compression) is
a prime suspect for "sounds way different." This pools the long-term average
spectrum (LTAS) of all spfy renders vs many v4 ref clips to SEE the channel:
bandwidth roll-off, spectral tilt, noise floor. Writes data/plots/channel_ltas.png
and prints band-energy ratios.

Run with the analysis venv:
    /home/wags/.venvs/speechify/bin/python channel_diag.py
"""
import sqlite3

import numpy as np

import config
import features as F

SPFY_DIR = config.DATA_DIR / "spfy"
N_FFT = 512


def ltas(paths, sr, max_clips=400):
    """Mean power spectrum (dB) over clips, each power-normalized so loud/quiet
    clips weigh equally."""
    acc = np.zeros(N_FFT // 2 + 1)
    win = np.hanning(N_FFT)
    used = 0
    for p in paths[:max_clips]:
        try:
            x, _ = F.load_mono(p, sr)
        except Exception:
            continue
        x = F.energy_trim(x, sr)
        if len(x) < N_FFT:
            continue
        hop = N_FFT // 2
        n = 1 + (len(x) - N_FFT) // hop
        ps = np.zeros(N_FFT // 2 + 1)
        for i in range(n):
            seg = x[i * hop: i * hop + N_FFT] * win
            ps += np.abs(np.fft.rfft(seg)) ** 2
        ps /= n
        tot = ps.sum() or 1.0
        acc += ps / tot
        used += 1
    acc /= max(used, 1)
    return 10 * np.log10(acc + 1e-12), used


def band_energy(db_curve, sr, edges):
    freqs = np.linspace(0, sr / 2, len(db_curve))
    lin = 10 ** (db_curve / 10)
    out = []
    for lo, hi in edges:
        m = (freqs >= lo) & (freqs < hi)
        out.append(lin[m].sum())
    return np.array(out)


def main():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    sr = config.ANALYSIS_SR

    con = sqlite3.connect(config.DB_PATH)
    spfy_paths = [str(SPFY_DIR / f"{s}.wav") for (s,) in
                  con.execute("SELECT slug FROM targets WHERE kind='cue'")]
    ref_paths = [p for (p,) in con.execute(
        "SELECT out_path FROM ref_clips WHERE kept=1 AND out_path IS NOT NULL")]
    con.close()

    spfy_db, n_s = ltas(spfy_paths, sr)
    ref_db, n_r = ltas(ref_paths, sr)
    freqs = np.linspace(0, sr / 2, len(spfy_db))
    # align levels at 300-1000 Hz (speech core) for shape comparison
    core = (freqs >= 300) & (freqs <= 1000)
    ref_db = ref_db - (ref_db[core].mean() - spfy_db[core].mean())

    fig, ax = plt.subplots(figsize=(11, 6))
    ax.plot(freqs, spfy_db, color="tab:red", lw=2, label=f"spfy Tom (n={n_s})")
    ax.plot(freqs, ref_db, color="tab:blue", lw=2, label=f"Speechify-4 / NWR (n={n_r})")
    ax.set_xlabel("frequency (Hz)")
    ax.set_ylabel("LTAS (dB, normalized; aligned 300–1000 Hz)")
    ax.set_title("Long-term average spectrum: spfy vs Speechify-4 broadcast channel")
    ax.legend()
    ax.grid(alpha=0.3)
    ax.set_xlim(0, sr / 2)
    config.PLOTS_DIR.mkdir(parents=True, exist_ok=True)
    fig.tight_layout()
    fig.savefig(config.PLOTS_DIR / "channel_ltas.png", dpi=95)
    plt.close(fig)

    edges = [(0, 300), (300, 1000), (1000, 2000), (2000, 3000),
             (3000, 4000), (4000, 5000), (5000, 6000), (6000, 8000)]
    es = band_energy(spfy_db, sr, edges)
    er = band_energy(ref_db, sr, edges)
    print("band(Hz)        spfy%   v4%    v4-spfy(dB)")
    for (lo, hi), a, b in zip(edges, es / es.sum() * 100, er / er.sum() * 100):
        d = 10 * np.log10((b + 1e-9) / (a + 1e-9))
        print(f"  {lo:4}-{hi:<5}    {a:5.1f}  {b:5.1f}   {d:+5.1f}")
    print(f"\nWrote {config.PLOTS_DIR / 'channel_ltas.png'} (spfy n={n_s}, v4 n={n_r})")


if __name__ == "__main__":
    main()
