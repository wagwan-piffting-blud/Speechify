#!/usr/bin/env python3
"""Build a StyleTTS2 reference bank that SPANS her pitch range.

⛔ THE DEFECT THIS FIXES. The bank every gap batch was rendered from
(`/home/wags/ctmp/donna_refrank`, 16 clips) spans **1.26 semitones** -- 167.8 to
180.5 Hz -- while her real recordings span 8.1 st (p1 135.6, p90 216.2). Render
pitch follows the style reference ([[project_st2_pitch_follows_style_ref]]), so
every synthetic line landed in one narrow band, and that is why 26-31% of our
preselection contexts are pitch-flat against jill's 0.3%
([[project_pools_are_pitch_flat_not_small]]).

Why 20-second clips were the trap: a median over a whole bulletin averages the
declination away. Phrase-sized segments keep the position -- a phrase-initial
segment sits high, a phrase-final one sits low -- so the bank spans the range
her voice actually covers.

Source is the ORIGINAL MP3 (`/mnt/d/__crs/wayback_by_speaker/donna`), which
reaches 6285 Hz, not the 8 kHz build copy that stops at 3994
([[project_donna_mp3s_hold_2k_more_bandwidth]]).

⚠ SNR is a GATE, not a tiebreak. Noise inflates pyin's apparent F0 range, so
ranking on range alone actively selects damaged audio, and the vocoder clones
the reference artefacts and all -- the recorded cause of "robotic/tinny"
(`/home/wags/ctmp/sovits/pick_clean_expressive.py`). Known-bad recording families are
dropped outright.

    py vb_refbank.py --out /home/wags/ctmp/donna_refwide --per-bucket 4
"""
import argparse
import os
import re
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

MP3 = Path(r"/mnt/d/__crs/wayback_by_speaker/donna")
TG = Path(r"/home/wags/ctmp/donnast2_tg8_gap4_flat_ob")
BAD = re.compile(r"^(okx_20100628|cle_2013031612|iwx_20070225174222|"
                 r"fgz_20100625060619|iln_20150817224738|ama_20081004204634)")
OUT_SR = 24000
MIN_SNR_DB = 34.0


def phrases(stem, min_s, max_s, gap_s=0.25):
    """Phrase spans from the word tier: split where the aligner left a pause."""
    try:
        from vb_slotsrc import tg_tiers
        t = tg_tiers(TG / f"{stem}.TextGrid")
    except Exception:
        return []
    words = [(a, b, s.strip()) for a, b, s in t.get("words", []) if s.strip()]
    if not words:
        return []
    out, cur = [], [words[0]]
    for prev, w in zip(words, words[1:]):
        if w[0] - prev[1] >= gap_s:
            out.append(cur)
            cur = [w]
        else:
            cur.append(w)
    out.append(cur)
    spans = []
    for grp in out:
        a, b = grp[0][0], grp[-1][1]
        if min_s <= (b - a) <= max_s and len(grp) >= 4:
            spans.append((a, b, " ".join(g[2] for g in grp)))
    return spans


def f0_stats(x, sr):
    win, hop = int(0.04 * sr), int(0.01 * sr)
    lo, hi = int(sr / 320.0), int(sr / 70.0)
    if len(x) < win * 8:
        return None
    n = 1 + (len(x) - win) // hop
    idx = np.arange(win)[None, :] + hop * np.arange(n)[:, None]
    fr = x[idx]
    fr = fr - fr.mean(axis=1, keepdims=True)
    nf = 1 << (2 * win - 1).bit_length()
    F = np.fft.rfft(fr, nf, axis=1)
    ac = np.fft.irfft(F * np.conj(F), nf, axis=1)[:, :hi + 1]
    z = ac[:, :1]
    ac = ac / np.where(z <= 0, 1.0, z)
    seg = ac[:, lo:hi + 1]
    k = np.argmax(seg, axis=1)
    pk = seg[np.arange(seg.shape[0]), k]
    f0 = sr / (lo + k).astype(float)
    f0 = f0[pk > 0.42]
    if f0.size < 40:
        return None
    p10, p50, p90 = np.percentile(f0, [10, 50, 90])
    return p50, 12.0 * np.log2(max(p90, 1e-6) / max(p10, 1e-6)), f0.size


def snr_db(x, sr):
    n = int(0.02 * sr)
    if len(x) < n * 8:
        return -1.0
    fr = x[:len(x) // n * n].reshape(-1, n)
    rms = np.sqrt((fr ** 2).mean(axis=1)) + 1e-12
    db = 20 * np.log10(rms)
    return float(np.percentile(db, 90) - np.percentile(db, 10))


def scan(job):
    stem, min_s, max_s = job
    p = MP3 / f"{stem}.mp3"
    if not p.is_file():
        return []
    try:
        x, sr = sf.read(str(p), dtype="float64", always_2d=False)
    except Exception:
        return []
    if x.ndim > 1:
        x = x.mean(axis=1)
    rows = []
    for a, b, txt in phrases(stem, min_s, max_s):
        s0, s1 = int(a * sr), int(b * sr)
        if s1 - s0 < sr:
            continue
        seg = x[s0:s1]
        st = f0_stats(seg, sr)
        if not st:
            continue
        sn = snr_db(seg, sr)
        if sn < MIN_SNR_DB:
            continue
        rows.append((stem, round(a, 3), round(b, 3), st[0], st[1], sn, txt))
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=r"/home/wags/ctmp/donna_refwide")
    ap.add_argument("--min-sec", type=float, default=2.5)
    ap.add_argument("--max-sec", type=float, default=8.0)
    ap.add_argument("--buckets", type=int, default=8)
    ap.add_argument("--per-bucket", type=int, default=4)
    ap.add_argument("--workers", type=int, default=20)
    a = ap.parse_args()

    stems = sorted({p.stem for p in MP3.glob("*.mp3")
                    if not BAD.match(p.stem)})
    print(f"{len(stems)} recordings after dropping flagged families")

    rows = []
    jobs = [(s, a.min_sec, a.max_sec) for s in stems]
    with ProcessPoolExecutor(max_workers=a.workers) as ex:
        for r in ex.map(scan, jobs, chunksize=2):
            rows.extend(r)
    if not rows:
        print("no usable phrases")
        return 1
    med = np.array([r[3] for r in rows])
    rng = np.array([r[4] for r in rows])
    print(f"{len(rows):,} phrase segments pass SNR >= {MIN_SNR_DB} dB")
    print(f"  F0 median  p5 {np.percentile(med, 5):.1f}  "
          f"p50 {np.median(med):.1f}  p95 {np.percentile(med, 95):.1f} Hz"
          f"   = {12 * np.log2(np.percentile(med, 95) / np.percentile(med, 5)):.2f} st")

    lo, hi = np.percentile(med, [3, 97])
    edges = np.linspace(lo, hi, a.buckets + 1)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for p in out.glob("*.wav"):
        p.unlink()
    man = []
    print(f"\n{'bucket Hz':<16}{'cands':>7}{'taken':>7}  examples")
    for i in range(a.buckets):
        sel = [r for r in rows if edges[i] <= r[3] < edges[i + 1]]
        # widest range first, SNR already gated -- expressive AND clean
        sel.sort(key=lambda r: (-r[4], -r[5]))
        keep = sel[:a.per_bucket]
        for j, r in enumerate(keep):
            stem, s, e = r[0], r[1], r[2]
            x, sr = sf.read(str(MP3 / f"{stem}.mp3"), dtype="float64",
                            always_2d=False)
            if x.ndim > 1:
                x = x.mean(axis=1)
            seg = x[int(s * sr):int(e * sr)]
            if sr != OUT_SR:
                from math import gcd
                g = gcd(int(sr), OUT_SR)
                seg = resample_poly(seg, OUT_SR // g, int(sr) // g)
            pk = float(np.max(np.abs(seg))) or 1.0
            seg = seg * (0.95 / pk)
            name = f"b{i:02d}_{int(round(r[3])):03d}hz_{stem}_{j}.wav"
            sf.write(str(out / name), seg.astype(np.float32), OUT_SR,
                     subtype="PCM_16")
            man.append((name, r[3], r[4], r[5], r[6]))
        ex_ = keep[0][6][:40] if keep else ""
        print(f"{edges[i]:6.1f}-{edges[i + 1]:<9.1f}{len(sel):>7}"
              f"{len(keep):>7}  {ex_}")

    with (out / "manifest.tsv").open("w", encoding="utf-8") as f:
        f.write("file\tf0_med\trange_st\tsnr_db\ttext\n")
        for n, m, rg, sn, tx in man:
            f.write(f"{n}\t{m:.1f}\t{rg:.2f}\t{sn:.1f}\t{tx}\n")
    ms = np.array([m for _n, m, _r, _s, _t in man])
    print(f"\nbank: {len(man)} references spanning {ms.min():.1f}-{ms.max():.1f}"
          f" Hz = {12 * np.log2(ms.max() / ms.min()):.2f} semitones")
    print(f"  (the old bank spanned 1.26 st)   -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
