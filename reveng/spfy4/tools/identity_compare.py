#!/usr/bin/env python3
"""
Big-picture architectural/identity comparison: REAL Speechify 3 (spfy_dumpwav)
vs cleanest Speechify 4 broadcast, same content, within the shared 0-4 kHz band.

Both engines are 8 kHz, so this compares what's left: voice IDENTITY (within-band
timbre via LTAS + centroid), voice QUALITY (HNR — harmonics-to-noise), and
NATURALNESS (spectral flux = frame-to-frame change; large/abrupt = concatenation
seams from a small unit corpus). Pairs sp3_X.wav / v4_X.wav in a folder.

    /home/wags/.venvs/speechify/bin/python identity_compare.py /home/wags/ctmp/golden
"""
import sys
from pathlib import Path

import numpy as np

import config
import features as F
import pron_compare as PC

NF = 512


def feats(path, sr):
    x, _ = F.load_mono(path, sr)
    x = F.energy_trim(x, sr)
    win = np.hanning(NF)
    hop = NF // 2
    n = 1 + max(0, (len(x) - NF) // hop)
    frames = [x[i * hop:i * hop + NF] for i in range(n)]
    P = np.array([np.abs(np.fft.rfft(f * win)) ** 2 for f in frames])
    fr = np.fft.rfftfreq(NF, 1 / sr)
    e = P.sum(1)
    speech = e >= np.percentile(e, 60)
    sub = fr < 4000
    Ps = P[speech][:, sub]
    ltas = Ps.mean(0)
    ltas = ltas / ltas.sum()
    centroid = float((fr[sub] * ltas).sum())
    Pn = Ps / (Ps.sum(1, keepdims=True) + 1e-12)
    flux = float(np.sqrt((np.diff(Pn, axis=0) ** 2).sum(1)).mean()) if len(Pn) > 1 else np.nan
    # HNR via normalized autocorrelation peak in the F0 lag range
    hnrs = []
    for i in np.where(speech)[0]:
        f = frames[i] - frames[i].mean()
        if (f ** 2).sum() < 1e-7:
            continue
        ac = np.correlate(f, f, "full")[len(f) - 1:]
        lo, hi = int(sr / 350), int(sr / 70)
        if hi < len(ac) and ac[0] > 0:
            r = np.clip(ac[lo:hi].max() / ac[0], 1e-4, 0.999)
            hnrs.append(10 * np.log10(r / (1 - r)))
    hnr = float(np.median(hnrs)) if hnrs else np.nan
    # median formants over speech frames (voice-identity fingerprint, channel-robust)
    order = int(2 + sr / 1000)
    fl = int(0.025 * sr)
    f1, f2, f3 = [], [], []
    for i in np.where(speech)[0]:
        seg = x[i * hop: i * hop + fl]
        if len(seg) < fl:
            continue
        fm = PC.frame_formants(seg, sr, order)
        if len(fm) >= 1:
            f1.append(fm[0])
        if len(fm) >= 2:
            f2.append(fm[1])
        if len(fm) >= 3:
            f3.append(fm[2])
    fmed = [float(np.median(v)) if v else np.nan for v in (f1, f2, f3)]
    return dict(fr=fr[sub], ltas=ltas, centroid=centroid, flux=flux, hnr=hnr,
                f1=fmed[0], f2=fmed[1], f3=fmed[2], dur=1000 * len(x) / sr)


def main():
    folder = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(r"/home/wags/ctmp/golden")
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    sr = config.ANALYSIS_SR

    pairs = []
    for sp3 in sorted(folder.glob("sp3_*.wav")):
        v4 = folder / sp3.name.replace("sp3_", "v4_")
        if v4.exists():
            pairs.append((sp3.stem.replace("sp3_", ""), sp3, v4))
    if not pairs:
        print("no sp3_*/v4_* pairs found in", folder)
        return

    fig, axes = plt.subplots(len(pairs), 1, figsize=(11, 2.6 * len(pairs)),
                             squeeze=False)
    print(f"{'phrase':16} | {'centroid Hz':>18} | {'HNR dB':>13} | {'flux':>13}")
    print(f"{'':16} | {'sp3':>8} {'v4':>9} | {'sp3':>6} {'v4':>6} | {'sp3':>6} {'v4':>6}")
    agg = {k: [] for k in ("dc", "dh", "df")}
    for i, (name, sp3, v4) in enumerate(pairs):
        a, b = feats(sp3, sr), feats(v4, sr)
        ax = axes[i][0]
        ax.plot(a["fr"], 10 * np.log10(a["ltas"] + 1e-12), color="tab:green",
                lw=2, label="Speechify 3 (real)")
        ax.plot(b["fr"], 10 * np.log10(b["ltas"] + 1e-12), color="tab:blue",
                lw=2, label="Speechify 4 (clean)")
        ax.set_ylabel(f"{name}\ndB", fontsize=8)
        ax.set_xlim(0, 4000)
        ax.legend(fontsize=7, loc="upper right")
        print(f"{name:16} | {a['centroid']:8.0f} {b['centroid']:9.0f} | "
              f"{a['hnr']:6.1f} {b['hnr']:6.1f} | {a['flux']:6.3f} {b['flux']:6.3f}")
        print(f"{'  formants F1/F2/F3':16} | sp3 {a['f1']:.0f}/{a['f2']:.0f}/{a['f3']:.0f}"
              f"   v4 {b['f1']:.0f}/{b['f2']:.0f}/{b['f3']:.0f}")
        agg["dc"].append(b["centroid"] - a["centroid"])
        agg["dh"].append(b["hnr"] - a["hnr"])
        agg["df"].append(b["flux"] - a["flux"])
        for k, kk in (("d1", "f1"), ("d2", "f2"), ("d3", "f3")):
            agg.setdefault(k, []).append(b[kk] - a[kk])
    axes[-1][0].set_xlabel("frequency (Hz)  —  within-band LTAS (voice timbre)")
    fig.suptitle("Speechify 3 (real engine) vs Speechify 4 (cleanest) — 0-4 kHz identity")
    fig.tight_layout()
    config.PLOTS_DIR.mkdir(parents=True, exist_ok=True)
    out = config.PLOTS_DIR / "identity_sp3_vs_sp4.png"
    fig.savefig(out, dpi=95)
    plt.close(fig)
    f = lambda v: f"{np.nanmedian(v):+.0f}" if v else "—"
    print(f"\nMedian v4 - sp3:  centroid {f(agg['dc'])} Hz   "
          f"HNR {np.median(agg['dh']):+.1f} dB   flux {np.median(agg['df']):+.3f}")
    print(f"Median formant delta (v4 - sp3):  F1 {f(agg['d1'])}  F2 {f(agg['d2'])}  "
          f"F3 {f(agg['d3'])} Hz")
    print("Formants match (small delta) => SAME vocal tract = same Tom (diff is channel/FE/prosody).")
    print("Formants differ (large delta) => DIFFERENT voice = a real architectural identity gap.")
    print(f"Wrote {out}")


if __name__ == "__main__":
    main()
