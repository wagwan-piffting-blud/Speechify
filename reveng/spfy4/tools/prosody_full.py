#!/usr/bin/env python3
"""
Timing-PRESERVING prosody comparison: clean DIRECT v4 vs real Speechify 3, the
SAME full sentence, in REAL TIME (no DTW warp — that's what erased the prosody
last time). Surfaces melody (F0 rise/fall, declination, phrase-final contours),
rhythm/pacing, and pause/phrase structure — the dimensions listeners call
"prosody/intonation". Driven by an SRT + the clean v4 audio file.

    /home/wags/.venvs/speechify/bin/python prosody_full.py --audio <mp3> --srt <srt> --cues 4,7,8
"""
import argparse
import re
import subprocess
import tempfile
from pathlib import Path

import numpy as np
import pyworld as pw

import config
import features as F

DUMPWAV = config.REPO_ROOT / "bin" / "spfy_dumpwav.exe"
HOP = 0.010


def parse_srt(path):
    cues = []
    text = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    for b in re.split(r"\r?\n\r?\n+", text):
        m = re.search(r"(\d\d):(\d\d):(\d\d)[,.](\d\d\d)\s*-->\s*"
                      r"(\d\d):(\d\d):(\d\d)[,.](\d\d\d)", b)
        if not m:
            continue
        g = [int(x) for x in m.groups()]
        s = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
        e = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
        lines = [ln for ln in b.splitlines()
                 if ln.strip() and not re.match(r"^\d+$", ln) and "-->" not in ln]
        t = " ".join(lines)
        sm = re.match(r"\[(\w+)\]\s*", t)
        cues.append((s, e, sm.group(1) if sm else None,
                     t[sm.end():].strip() if sm else t.strip()))
    return cues


def slice_v4(audio, s, e, out, pad=0.12):
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-ss", f"{max(0, s - pad):.2f}",
                    "-i", audio, "-t", f"{e - s + 2 * pad:.2f}", "-ac", "1",
                    "-ar", str(config.ANALYSIS_SR), out],
                   capture_output=True, timeout=60)


def synth_sp3(text, out):
    subprocess.run([str(DUMPWAV), text, out], capture_output=True, text=True, timeout=90)


def melody(path):
    from denoise import denoise as _dn
    x, sr = F.load_mono(path, config.ANALYSIS_SR)
    x = F.energy_trim(x, sr)
    x = _dn(x, sr)                                   # clean both sides identically
    f0, t = pw.harvest(x, sr, f0_floor=70, f0_ceil=260, frame_period=HOP * 1000)
    f0 = pw.stonemask(x, f0, t, sr)
    rms = F.short_time_rms(x, sr, hop_ms=HOP * 1000)
    n = min(len(f0), len(rms))
    f0 = F.clean_f0_octave(f0[:n], rms[:n])          # octave + low-energy gate
    st = F.smooth_st(F.hz_to_st(f0))
    rms = rms[:n]
    # pauses: rms < 8% of peak for >= 120 ms, internal only
    thr = rms.max() * 0.08
    sil = rms < thr
    pauses = []
    i = 0
    while i < n:
        if sil[i]:
            j = i
            while j < n and sil[j]:
                j += 1
            if (j - i) * HOP >= 0.12 and i > 0 and j < n:
                pauses.append((i * HOP, j * HOP))
            i = j
        else:
            i += 1
    v = st[~np.isnan(st)]
    decl = np.polyfit(np.arange(n)[~np.isnan(st)] / max(1, n - 1), v, 1)[0] if len(v) > 4 else np.nan
    return dict(st=st, rms=rms, dur=n * HOP, pauses=pauses,
                f0_range=float(np.percentile(v, 95) - np.percentile(v, 5)) if len(v) else np.nan,
                f0_med=float(np.median(v)) if len(v) else np.nan, decl=float(decl))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--audio", required=True)
    ap.add_argument("--srt", required=True)
    ap.add_argument("--cues", default="")
    args = ap.parse_args()
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    cues = parse_srt(args.srt)
    idxs = [int(x) for x in args.cues.split(",") if x] or list(range(1, min(6, len(cues) + 1)))
    sel = [(i, cues[i - 1]) for i in idxs if 1 <= i <= len(cues)
           and (cues[i - 1][2] or "").lower() == "tom"]

    fig, axes = plt.subplots(len(sel), 1, figsize=(13, 3.0 * len(sel)), squeeze=False)
    name = Path(args.audio).stem[:24]
    print(f"{'cue':>3} | {'v4 dur':>7} {'sp3 dur':>7} {'rate':>5} | "
          f"{'v4 pau':>6} {'sp3 pau':>7} | {'v4 rng':>6} {'sp3 rng':>7} | "
          f"{'v4 decl':>7} {'sp3 decl':>8}")
    with tempfile.TemporaryDirectory() as td:
        for k, (ci, (s, e, _spk, text)) in enumerate(sel):
            v4 = str(Path(td) / f"v4_{ci}.wav")
            s3 = str(Path(td) / f"s3_{ci}.wav")
            slice_v4(args.audio, s, e, v4)
            synth_sp3(text, s3)
            a, b = melody(v4), melody(s3)
            ax = axes[k][0]
            ta = np.arange(len(a["st"])) * HOP
            tb = np.arange(len(b["st"])) * HOP
            ax.plot(ta, a["st"], color="tab:blue", lw=1.8, label="Speechify 4 (clean)")
            ax.plot(tb, b["st"], color="tab:red", lw=1.6, label="Speechify 3 (real)")
            for (p0, p1) in a["pauses"]:
                ax.axvspan(p0, p1, color="tab:blue", alpha=0.10)
            for (p0, p1) in b["pauses"]:
                ax.axvspan(p0, p1, color="tab:red", alpha=0.08)
            ax.set_ylabel(f"cue {ci}\nF0 st", fontsize=8)
            ax.set_title(text[:88], fontsize=8)
            if k == 0:
                ax.legend(fontsize=7, loc="upper right")
            rate = a["dur"] / b["dur"] if b["dur"] else np.nan
            print(f"{ci:>3} | {a['dur']:7.2f} {b['dur']:7.2f} {rate:5.2f} | "
                  f"{len(a['pauses']):6d} {len(b['pauses']):7d} | "
                  f"{a['f0_range']:6.1f} {b['f0_range']:7.1f} | "
                  f"{a['decl']:7.2f} {b['decl']:8.2f}")
    axes[-1][0].set_xlabel("time (s) — REAL time, onset-aligned (no warp); shaded = pauses")
    fig.suptitle(f"Prosody (real-time): Speechify 4 vs Speechify 3  |  {name}")
    fig.tight_layout()
    config.PLOTS_DIR.mkdir(parents=True, exist_ok=True)
    out = config.PLOTS_DIR / f"prosody_{name}.png"
    fig.savefig(out, dpi=95)
    plt.close(fig)
    print(f"\nWrote {out}")


if __name__ == "__main__":
    main()
