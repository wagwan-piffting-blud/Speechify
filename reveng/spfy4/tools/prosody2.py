#!/usr/bin/env python3
"""
Prosody re-approach (user: the difference is INTONATION/MELODY + RHYTHM/PACING/
PHRASING). Compares clean direct v4 vs real Speechify 3 (same text, REAL time,
no warp) on:
  * RHYTHM (energy-based, F0-free, robust): syllable beats (energy peaks),
    articulation rate, beat-interval regularity.
  * PHRASING (energy-based): pause count + PLACEMENT (where breaks fall).
  * MELODY (CREPE F0, the only tracker that survives v4 — heavily gated+smoothed
    for gross SHAPE; pyworld was hopeless here).

    /home/wags/.venvs/speechify/bin/python prosody2.py --audio <mp3> --srt <srt> --cues 4,8
"""
import argparse
import re
import subprocess
import tempfile
from pathlib import Path

import numpy as np
from scipy.signal import find_peaks, medfilt

import config
import features as F

DUMPWAV = config.REPO_ROOT / "bin" / "spfy_dumpwav.exe"
ASR_PY = Path(r"/home/wags/.venvs/speechify/bin/python")
CREPE = config.TOOLS_DIR / "crepe_extract.py"
HOP = 0.010


def parse_srt(path):
    cues = []
    for b in re.split(r"\r?\n\r?\n+", Path(path).read_text(encoding="utf-8-sig", errors="replace")):
        m = re.search(r"(\d\d):(\d\d):(\d\d)[,.](\d\d\d)\s*-->\s*(\d\d):(\d\d):(\d\d)[,.](\d\d\d)", b)
        if not m:
            continue
        g = [int(x) for x in m.groups()]
        s, e = g[0]*3600+g[1]*60+g[2]+g[3]/1000, g[4]*3600+g[5]*60+g[6]+g[7]/1000
        lines = [ln for ln in b.splitlines() if ln.strip() and not re.match(r"^\d+$", ln) and "-->" not in ln]
        t = " ".join(lines)
        sm = re.match(r"\[(\w+)\]\s*", t)
        cues.append((s, e, sm.group(1) if sm else None, t[sm.end():].strip() if sm else t.strip()))
    return cues


def slice_v4(audio, s, e, out, pad=0.10):
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-ss", f"{max(0,s-pad):.2f}",
                    "-i", audio, "-t", f"{e-s+2*pad:.2f}", "-ac", "1", "-ar",
                    str(config.ANALYSIS_SR), out], capture_output=True, timeout=60)


def crepe_st(wav):
    with tempfile.TemporaryDirectory() as td:
        npy = str(Path(td) / "f0.npy")
        r = subprocess.run([str(ASR_PY), str(CREPE), wav, npy],
                           capture_output=True, text=True, timeout=180)
        if not Path(npy).exists():
            return None
        f0, pd = np.load(npy)
    st = 12 * np.log2(np.clip(f0, 1, None) / 100.0)
    st[pd < 0.40] = np.nan                      # gate low-confidence frames
    # interpolate short gaps, then smooth, for gross SHAPE
    idx = np.arange(len(st))
    good = ~np.isnan(st)
    if good.sum() < 4:
        return st
    st = np.interp(idx, idx[good], st[good])
    st = medfilt(st, 7)
    # octave guard toward median
    med = np.median(st)
    st[st > med + 9] -= 12
    st[st < med - 9] += 12
    st[~good_within_gap(good, 30)] = np.nan     # blank long gaps (>300ms)
    return st


def good_within_gap(good, max_gap):
    """True where a NaN run is short enough to trust the interpolation."""
    out = good.copy()
    i = 0
    n = len(good)
    while i < n:
        if not good[i]:
            j = i
            while j < n and not good[j]:
                j += 1
            if (j - i) <= max_gap:
                out[i:j] = True
            i = j
        else:
            i += 1
    return out


def rhythm(wav):
    x, sr = F.load_mono(wav, config.ANALYSIS_SR)
    x = F.energy_trim(x, sr)
    rms = F.short_time_rms(x, sr, frame_ms=25, hop_ms=HOP * 1000)
    env = medfilt(rms / (rms.max() or 1), 5)
    logenv = 20 * np.log10(env + 1e-3)
    # syllable beats = peaks in the energy envelope
    peaks, _ = find_peaks(logenv, distance=int(0.10 / HOP), prominence=4)
    beats = peaks * HOP
    # pauses = sub-threshold runs >= 120 ms (internal)
    sil = env < 0.10
    pauses = []
    i, n = 0, len(env)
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
    dur = n * HOP
    speech_t = dur - sum(p1 - p0 for p0, p1 in pauses)
    art_rate = len(beats) / speech_t if speech_t else np.nan       # beats/s of speech
    ibi = np.diff(beats)
    cv = float(np.std(ibi) / np.mean(ibi)) if len(ibi) > 1 else np.nan
    return dict(env=env, dur=dur, beats=beats, pauses=pauses,
                art_rate=art_rate, beat_cv=cv)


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
    idxs = [int(x) for x in args.cues.split(",") if x]
    sel = [(i, cues[i-1]) for i in idxs if 1 <= i <= len(cues)
           and (cues[i-1][2] or "").lower() == "tom"]

    fig, axes = plt.subplots(len(sel), 2, figsize=(15, 3.0 * len(sel)), squeeze=False)
    name = Path(args.audio).stem[:22]
    print(f"{'cue':>3} | {'v4 rate':>7} {'s3 rate':>7} | {'v4 cv':>6} {'s3 cv':>6} | "
          f"{'v4 pau':>6} {'s3 pau':>6} | {'v4 dur':>6} {'s3 dur':>6}")
    with tempfile.TemporaryDirectory() as td:
        for k, (ci, (s, e, _sp, text)) in enumerate(sel):
            v4 = str(Path(td) / f"v4_{ci}.wav")
            s3 = str(Path(td) / f"s3_{ci}.wav")
            slice_v4(args.audio, s, e, v4)
            subprocess.run([str(DUMPWAV), text, s3], capture_output=True, text=True, timeout=90)
            rv, rs = rhythm(v4), rhythm(s3)
            mv, ms = crepe_st(v4), crepe_st(s3)
            # melody panel
            ax0 = axes[k][0]
            if mv is not None:
                ax0.plot(np.arange(len(mv)) * HOP, mv, color="tab:blue", lw=1.8, label="Spfy4")
            if ms is not None:
                ax0.plot(np.arange(len(ms)) * HOP, ms, color="tab:red", lw=1.5, label="Spfy3")
            ax0.set_ylabel(f"cue {ci}\nF0 st (CREPE)", fontsize=8)
            if k == 0:
                ax0.legend(fontsize=7)
            ax0.set_title("MELODY  |  " + text[:54], fontsize=8)
            # rhythm panel
            ax1 = axes[k][1]
            ax1.plot(np.arange(len(rv["env"])) * HOP, rv["env"], color="tab:blue", lw=1.3)
            ax1.plot(np.arange(len(rs["env"])) * HOP, rs["env"], color="tab:red", lw=1.1)
            ax1.plot(rv["beats"], np.full(len(rv["beats"]), 1.05), "v", color="tab:blue", ms=4)
            ax1.plot(rs["beats"], np.full(len(rs["beats"]), 1.12), "v", color="tab:red", ms=4)
            for p0, p1 in rv["pauses"]:
                ax1.axvspan(p0, p1, color="tab:blue", alpha=0.12)
            for p0, p1 in rs["pauses"]:
                ax1.axvspan(p0, p1, color="tab:red", alpha=0.10)
            ax1.set_title("RHYTHM (energy + beats + pauses)", fontsize=8)
            print(f"{ci:>3} | {rv['art_rate']:7.2f} {rs['art_rate']:7.2f} | "
                  f"{rv['beat_cv']:6.2f} {rs['beat_cv']:6.2f} | "
                  f"{len(rv['pauses']):6d} {len(rs['pauses']):6d} | "
                  f"{rv['dur']:6.2f} {rs['dur']:6.2f}")
    fig.suptitle(f"Prosody v4 vs Speechify3 (real-time): melody + rhythm  |  {name}")
    fig.tight_layout()
    config.PLOTS_DIR.mkdir(parents=True, exist_ok=True)
    out = config.PLOTS_DIR / f"prosody2_{name}.png"
    fig.savefig(out, dpi=92)
    plt.close(fig)
    print(f"\nWrote {out}  (rate=beats/s of speech; cv=beat-interval regularity)")


if __name__ == "__main__":
    main()
