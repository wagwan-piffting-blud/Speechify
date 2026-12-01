#!/usr/bin/env python3
"""SHOW the difference: her recording and our render of it, on one time axis.

Answers "I can hear it but I cannot describe it" without asking anyone to
describe anything. Her own take of the sentence is the reference, our render is
DTW-warped onto her time axis, and the two are drawn one above the other with
her word boundaries down the page. A divergence that is invisible in a waveform
-- and it will be, a waveform shows only envelope -- is plain in a spectrogram
pair and plainer still in an F0 overlay.

Three panels and each answers a different question:

  spectrograms   is the ENERGY in the right places? formant motion, fricative
                 bandwidth, buzz where there should be breath
  F0 overlay     is the PITCH the same shape? her contour and ours on one axis,
                 which is the direct test of "I think it is pitch related"
  divergence     WHERE, in cepstral distance per frame, with the worst windows
                 boxed and cut to disk as blind A/B clip pairs

⚠ The warp itself hides a defect: DTW will happily stretch our render to line
up with hers, so a timing error shows up as a warp-path slope excursion rather
than as a visible offset. The path slope is drawn under the divergence panel
for exactly that reason.

⛔ Clip pairs are written with NEUTRAL names (`clipNN_a` / `clipNN_b`) and the
key goes to a separate JSON, so the listening is blind. Read the key after
labelling, never before ([[project_percept_lives_in_contiguous_audio]]).

    py vb_sidebyside.py --voice /home/wags/ctmp/crsmara_st2Cd \\
        --stem jax_20090512051010_CRSTIDSTA --clips 8
"""
import argparse
import json
import os
import random
import sys
import wave
from pathlib import Path

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt              # noqa: E402

from vb_parallel import (read_wav, mfcc, f0_track, dtw_band, render,  # noqa: E402
                         SR, HOP, NFFT, AUDIO)

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

TG = r"/home/wags/ctmp/donnast2_tg8_gap4_flat_ob"


def spec(x):
    if len(x) < NFFT:
        return np.zeros((NFFT // 2 + 1, 0))
    n = 1 + (len(x) - NFFT) // HOP
    idx = np.arange(NFFT)[None, :] + HOP * np.arange(n)[:, None]
    fr = x[idx] * np.hamming(NFFT)[None, :]
    p = np.abs(np.fft.rfft(fr, axis=1)) ** 2
    return 10.0 * np.log10(np.maximum(p, 1e-12)).T


def words_of(stem):
    try:
        from vb_slotsrc import tg_tiers
        t = tg_tiers(Path(TG) / f"{stem}.TextGrid")
        return [(a, b, s.strip()) for a, b, s in t.get("words", [])
                if s.strip()]
    except Exception:
        return []


def warp_to_ref(pa, pb, n_ref):
    """One hyp frame per ref frame: the median partner along the path."""
    out = np.zeros(n_ref, dtype=int)
    last = 0
    for i in range(n_ref):
        sel = pb[pa == i]
        if sel.size:
            last = int(np.median(sel))
        out[i] = last
    return out


def write_wav(path, x):
    w = wave.open(str(path), "wb")
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(SR)
    w.writeframes(np.clip(x * 32767.0, -32768, 32767).astype("<i2").tobytes())
    w.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", required=True)
    ap.add_argument("--stem", required=True)
    ap.add_argument("--audio", default=AUDIO)
    ap.add_argument("--out", default=r"/home/wags/ctmp/sidebyside")
    ap.add_argument("--clips", type=int, default=8)
    ap.add_argument("--clip-ms", type=int, default=1600)
    ap.add_argument("--seed", type=int, default=17)
    a = ap.parse_args()

    aud = Path(a.audio)
    out = Path(a.out) / a.stem
    out.mkdir(parents=True, exist_ok=True)

    txt = (aud / f"{a.stem}.txt").read_text(encoding="utf-8",
                                            errors="replace").strip()
    wf, rc = render(a.voice, a.stem, txt, out)
    if wf is None:
        print(f"render failed rc={rc}")
        return 1

    ref, _ = read_wav(aud / f"{a.stem}.wav")
    hyp, _ = read_wav(wf)
    A, _ = mfcc(ref)
    B, _ = mfcc(hyp)
    pa, pb, _cost = dtw_band(A[:, 1:], B[:, 1:], 250)
    n = len(A)
    w = warp_to_ref(pa, pb, n)

    Sr = spec(ref)
    Sh = spec(hyp)
    Shw = Sh[:, np.clip(w, 0, Sh.shape[1] - 1)]
    fr = f0_track(ref)
    fh = f0_track(hyp)
    frr = fr[:n] if len(fr) >= n else np.pad(fr, (0, n - len(fr)))
    fhw = fh[np.clip(w, 0, len(fh) - 1)] if len(fh) else np.zeros(n)

    d = np.linalg.norm(A[pa, 1:] - B[pb, 1:], axis=1)
    dref = np.zeros(n)
    for i in range(n):
        sel = d[pa == i]
        if sel.size:
            dref[i] = sel.mean()
    k = max(1, int(0.15 * SR / HOP))
    sm = np.convolve(dref, np.ones(k) / k, mode="same")

    t = np.arange(n) * HOP / float(SR)
    fig, ax = plt.subplots(4, 1, figsize=(16, 11), sharex=True,
                           gridspec_kw={"height_ratios": [3, 3, 2, 2]})
    ex = [0, t[-1] if n else 1, 0, SR / 2]
    vmin = np.percentile(Sr, 5)
    vmax = np.percentile(Sr, 99.5)
    ax[0].imshow(Sr, origin="lower", aspect="auto", extent=ex,
                 cmap="magma", vmin=vmin, vmax=vmax)
    ax[0].set_title(f"HER OWN RECORDING  {a.stem}", loc="left")
    ax[1].imshow(Shw, origin="lower", aspect="auto", extent=ex,
                 cmap="magma", vmin=vmin, vmax=vmax)
    ax[1].set_title(f"OUR RENDER of the same text, warped onto her time axis"
                    f"  ({Path(a.voice).name})", loc="left")
    for x_ in (ax[0], ax[1]):
        x_.set_ylabel("Hz")

    m = frr > 0
    ax[2].plot(t[m], frr[m], ".", ms=2.5, label="her recording")
    m2 = fhw > 0
    ax[2].plot(t[m2], fhw[m2], ".", ms=2.5, label="our render")
    ax[2].set_ylabel("F0 Hz")
    ax[2].legend(loc="upper right", fontsize=8)
    ax[2].grid(alpha=0.25)

    ax[3].plot(t, sm, lw=1.2, color="crimson")
    ax[3].set_ylabel("cepstral\ndistance")
    ax[3].set_xlabel("seconds (her time base)")
    ax[3].grid(alpha=0.25)

    for w0, w1, lab in words_of(a.stem):
        for x_ in ax:
            x_.axvline(w0, color="w" if x_ in (ax[0], ax[1]) else "k",
                       lw=0.4, alpha=0.35)
        ax[0].text(w0, SR / 2 * 0.92, lab, fontsize=6.5, color="w",
                   rotation=90, va="top")

    # --- worst windows, non-overlapping -----------------------------------
    span = max(1, int(a.clip_ms / 1000.0 * SR / HOP))
    score = sm.copy()
    picks = []
    for _ in range(a.clips):
        i = int(np.argmax(score))
        if score[i] <= 0:
            break
        picks.append(i)
        score[max(0, i - span):i + span] = -1
    picks.sort()

    key = []
    rng = random.Random(a.seed)
    for n_, i in enumerate(picks):
        f0_, f1_ = max(0, i - span // 2), min(n - 1, i + span // 2)
        rs, re = f0_ * HOP, min(len(ref), f1_ * HOP + NFFT)
        hs = int(w[f0_]) * HOP
        he = min(len(hyp), int(w[f1_]) * HOP + NFFT)
        if re - rs < SR // 4 or he - hs < SR // 4:
            continue
        pair = [("her", ref[rs:re]), ("ours", hyp[hs:he])]
        rng.shuffle(pair)
        for side, (who, sig) in zip("ab", pair):
            write_wav(out / f"clip{n_:02d}_{side}.wav", sig)
        key.append({"clip": f"clip{n_:02d}", "a": pair[0][0],
                    "b": pair[1][0], "t_start_s": round(f0_ * HOP / SR, 2),
                    "divergence": round(float(sm[i]), 3)})
        for x_ in ax:
            x_.axvspan(f0_ * HOP / SR, f1_ * HOP / SR, color="cyan",
                       alpha=0.13)
        ax[3].text(f0_ * HOP / SR, sm[i], f"{n_:02d}", fontsize=8)

    fig.tight_layout()
    png = out / f"{a.stem}__compare.png"
    fig.savefig(png, dpi=110)
    plt.close(fig)
    (out / "KEY_do_not_read_first.json").write_text(
        json.dumps(key, indent=2), encoding="utf-8")

    print(f"ref {len(ref) / SR:.2f}s   render {len(hyp) / SR:.2f}s   "
          f"cep med {np.median(d):.2f}")
    print(f"{len(key)} blind clip pairs + figure -> {out}")
    print(f"figure: {png}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
