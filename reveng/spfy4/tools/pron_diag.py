#!/usr/bin/env python3
"""
Pass 2b — per-phrase pronunciation/voice diagnostic.

Side-by-side spectrograms (0–8 kHz) of the spfy Tom render vs Speechify-4 ref
clips for one target, to SEE the channel (bandwidth, noise floor, formants) and
spot pronunciation/voice differences the phone recognizer can't get from the
degraded broadcast audio. Also prints spfy's FE phonemes.

Run with the analysis venv:
    /home/wags/.venvs/speechify/bin/python pron_diag.py --slug <slug> [--refs 2]
"""
import argparse
import json
import sqlite3

import numpy as np

import config
import features as F

SPFY_DIR = config.DATA_DIR / "spfy"


def spectrogram(x, sr, n_fft=512, hop=128):
    win = np.hanning(n_fft)
    n = 1 + max(0, (len(x) - n_fft) // hop)
    S = np.empty((n_fft // 2 + 1, n))
    for i in range(n):
        seg = x[i * hop: i * hop + n_fft]
        if len(seg) < n_fft:
            seg = np.pad(seg, (0, n_fft - len(seg)))
        S[:, i] = np.abs(np.fft.rfft(seg * win))
    return 20 * np.log10(S + 1e-6)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--slug", required=True)
    ap.add_argument("--refs", type=int, default=2)
    args = ap.parse_args()
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    con = sqlite3.connect(config.DB_PATH)
    pattern = con.execute("SELECT pattern FROM targets WHERE slug=?",
                          (args.slug,)).fetchone()
    pattern = pattern[0] if pattern else args.slug
    refs = [p for (p,) in con.execute(
        "SELECT out_path FROM ref_clips WHERE slug=? AND kept=1 AND out_path "
        "IS NOT NULL LIMIT ?", (args.slug, args.refs)).fetchall()]
    con.close()

    clips = [("spfy Tom", SPFY_DIR / f"{args.slug}.wav")]
    clips += [(f"Speechify-4 #{i+1}", p) for i, p in enumerate(refs)]

    fig, axes = plt.subplots(len(clips), 1, figsize=(13, 3 * len(clips)),
                             squeeze=False)
    sr = config.ANALYSIS_SR
    for i, (label, path) in enumerate(clips):
        x, _ = F.load_mono(path, sr)
        x = F.energy_trim(x, sr)
        S = spectrogram(x, sr)
        ax = axes[i][0]
        ax.imshow(S, origin="lower", aspect="auto", cmap="magma",
                  extent=[0, len(x) / sr, 0, sr / 2], vmin=S.max() - 70,
                  vmax=S.max())
        ax.set_ylabel(f"{label}\nHz")
        ax.set_ylim(0, sr / 2)
    axes[-1][0].set_xlabel("time (s)")
    fig.suptitle(f"{args.slug}  |  {pattern[:70]}")
    fig.tight_layout()
    config.PLOTS_DIR.mkdir(parents=True, exist_ok=True)
    out = config.PLOTS_DIR / f"pron_{args.slug}.png"
    fig.savefig(out, dpi=95)
    plt.close(fig)

    fe = config.DATA_DIR / "fe_phonemes.json"
    if fe.exists():
        d = json.loads(fe.read_text(encoding="utf-8")).get(args.slug)
        if d:
            print("spfy FE: " + " | ".join(" ".join(w["phones"]) for w in d["words"]))
    print(f"Wrote {out}")


if __name__ == "__main__":
    main()
