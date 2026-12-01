#!/usr/bin/env python3
"""Match EVERY SOURCE RECORDING's spectrum to a target bank's, one curve each.

`vb_bandmatch.py` derives ONE pooled curve for a whole source bank. That is the
right shape when the source is a single chain -- AT&T Crystal against Donna --
and the wrong shape here. The off-air archive is 1,967 utterances cut from 264
recordings off 176 callsigns across fifteen years, and its HF tilt varies by
7.1 dB p75-p25 *within itself*, against 1.8 dB inside the direct bank. A single
pooled curve moves that distribution bodily and leaves its width untouched, so
the unit selector still steps between timbres every time it changes recording.

So: one curve per source recording, each onto the same target.

⭐ MEASURED BEFORE IT WAS WRITTEN. Simulated on the measured band vectors,
per-recording correction takes the HF-tilt spread 7.1 -> 3.0 dB at cut 12 /
boost 6, against the direct bank's own floor of 1.8, and costs ZERO hours --
every utterance is kept and only its EQ changes. Pooled correction, and
cut-only correction, both stall near 4.7.

⚠ BOOST IS NOT OPTIONAL HERE, and it is not free. `vb_bandmatch` defaults
--max-boost 0 because lifting a band a station rolled off lifts that band's
NOISE, not its signal. But cut-only stalls at 4.7 dB precisely because much of
this material is DULLER than the target, so some boost has to be allowed. The
consequence is that the noise gate has to run AFTER this pass, on post-EQ SNR:
gate first and you keep material this then ruins.

⚠ ZERO PHASE, BY FFT -- inherited from vb_bandmatch and non-negotiable. Every
alignment in the corpus (TextGrid, .sp, .f0) is in the audio's own time base, so
a filter with group delay would slide every unit boundary against its label.

⚠ Sidecars are HARDLINKED, never rewritten. `.fe`, `.sp`, `.lab`, `.txt` are
text and timing; `.f0` is a pitch track and EQ does not move pitch. So the
TextGrids stay valid too and no realignment is needed.

    python vb_bandmatch_rec.py --dir /home/wags/ctmp/px2d_audio --out /home/wags/ctmp/px2e_audio \\
        --manifest /home/wags/ctmp/crs_corpus/manifest_donna.json --max-cut 12 --max-boost 6
"""

import argparse
import json
import os
import shutil
import sys
import wave
from collections import defaultdict

import numpy as np

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

NFFT = 512          # 64 ms at 8 kHz: a tilt, not a comb
MIN_GROUP_SEC = 8.0  # below this a group's LTAS is noise, not a channel


def read_wav(path):
    with wave.open(path, "rb") as w:
        ch, sr = w.getnchannels(), w.getframerate()
        pcm = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")
    if ch > 1:
        pcm = pcm.reshape(-1, ch).mean(axis=1)
    return sr, pcm.astype(np.float64)


def write_wav(path, sr, pcm16):
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm16.astype("<i2").tobytes())


def ltas(paths, nfft=NFFT):
    """Pooled long-term average spectrum over speech frames only."""
    acc = np.zeros(nfft // 2 + 1)
    used = 0
    sr0 = 0
    secs = 0.0
    for p in paths:
        try:
            sr, x = read_wav(p)
        except Exception:                                   # noqa: BLE001
            continue
        if len(x) < nfft * 2:
            continue
        hop = nfft // 2
        n = 1 + (len(x) - nfft) // hop
        idx = np.arange(nfft)[None, :] + hop * np.arange(n)[:, None]
        fr = x[idx] * np.hanning(nfft)[None, :]
        sp = np.abs(np.fft.rfft(fr, axis=1)) ** 2
        tot = sp.sum(axis=1)
        # Speech frames only: silence would let the noise floor set the curve.
        keep = tot > np.percentile(tot, 95) / 1000.0
        if keep.sum() < 4:
            continue
        m = sp[keep].mean(axis=0)
        acc += m / max(m.sum(), 1e-20)
        used += 1
        secs += len(x) / sr
        sr0 = sr
    return (acc / used if used else acc), used, sr0, secs


def smooth_log(freq, y_db, oct_frac=1.0 / 3.0):
    out = np.empty_like(y_db)
    f = np.maximum(freq, 1.0)
    for i, fc in enumerate(f):
        lo, hi = fc * 2 ** (-oct_frac / 2), fc * 2 ** (oct_frac / 2)
        m = (f >= lo) & (f <= hi)
        out[i] = y_db[m].mean() if m.any() else y_db[i]
    return out


def curve_from(S, T, freq, cut, boost):
    eps = 1e-12
    c = smooth_log(freq, 10.0 * np.log10((T + eps) / (S + eps)))
    # Anchor where the banks already agree: below 800 Hz is most of the energy,
    # so anchoring there keeps overall loudness put and leaves the level
    # question to spfy_vb_build --level-target.
    anchor = (freq >= 100) & (freq <= 800)
    c -= c[anchor].mean()
    return np.clip(c, -abs(cut), abs(boost))


def apply_curve(x, sr, freq, gain):
    n = len(x)
    pad = 1
    while pad < n + NFFT * 4:
        pad *= 2
    X = np.fft.rfft(x, pad)
    g = np.interp(np.fft.rfftfreq(pad, 1.0 / sr), freq, gain)
    return np.fft.irfft(X * g, pad)[:n]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--manifest", default=None,
                    help="JSON with items[].stem and items[].rel; groups are "
                         "source recordings. Without it, groups come from the "
                         "stem, which is less reliable.")
    ap.add_argument("--src-rule", default="digit", choices=("digit", "prefix"),
                    help="which files to FILTER. 'digit' = stems starting with "
                         "a digit (the archive cuts); everything else is the "
                         "TARGET bank")
    ap.add_argument("--src-prefix", default="")
    ap.add_argument("--target-rule", default="direct",
                    choices=("direct", "rest"),
                    help="'direct' = only <office>_<8+digits> stems, the one "
                         "clean chain. 'rest' = everything not filtered, which "
                         "would let the st2 vocoder set the target.")
    ap.add_argument("--max-cut", type=float, default=12.0)
    ap.add_argument("--max-boost", type=float, default=6.0)
    ap.add_argument("--min-group-sec", type=float, default=MIN_GROUP_SEC)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    import re
    DIRECT = re.compile(r"^[a-z]{3}_[0-9]{8,}")

    files = [f for f in sorted(os.listdir(a.dir)) if f.lower().endswith(".wav")]
    if a.src_rule == "digit":
        src = [f for f in files if f[0].isdigit()]
    else:
        src = [f for f in files if f.startswith(a.src_prefix)]
    srcset = set(src)
    if a.target_rule == "direct":
        tgt = [f for f in files if DIRECT.match(f)]
    else:
        tgt = [f for f in files if f not in srcset]
    print(f"  {len(src)} source file(s) to filter, {len(tgt)} target file(s)")
    if not src or not tgt:
        raise SystemExit("nothing to do")

    groups = defaultdict(list)
    if a.manifest:
        man = json.loads(open(a.manifest, encoding="utf-8").read())["items"]
        rel = {i["stem"]: i["rel"] for i in man}
        for f in src:
            groups[rel.get(f[:-4], "UNGROUPED")].append(f)
    else:
        for f in src:
            # 00000_KEC49_cycle_2016_0001 -> KEC49_cycle_2016
            parts = f[:-4].split("_")
            groups["_".join(parts[1:-1]) or "UNGROUPED"].append(f)
    print(f"  {len(groups)} source recording group(s)")

    T, nt, sr, _ = ltas([os.path.join(a.dir, f) for f in tgt])
    freq = np.fft.rfftfreq(NFFT, 1.0 / sr)
    print(f"  target LTAS from {nt} file(s) at {sr} Hz")

    Sall, _, _, _ = ltas([os.path.join(a.dir, f) for f in src])
    pooled = curve_from(Sall, T, freq, a.max_cut, a.max_boost)
    print(f"  pooled fallback curve: "
          f"{pooled[(freq >= 2500)].mean():+.2f} dB above 2.5 kHz")

    curves = {}
    small = 0
    for key, fs in groups.items():
        S, n, _, secs = ltas([os.path.join(a.dir, f) for f in fs])
        if n == 0 or secs < a.min_group_sec:
            curves[key] = pooled
            small += 1
            continue
        curves[key] = curve_from(S, T, freq, a.max_cut, a.max_boost)
    print(f"  {len(curves) - small} own curve(s), {small} fell back to pooled "
          f"(under {a.min_group_sec:.0f}s)")

    hf = (freq >= 2500)
    vals = np.array([c[hf].mean() for c in curves.values()])
    print(f"\n  HF correction across recordings (dB above 2.5 kHz):")
    print(f"    p10 {np.percentile(vals,10):+.2f}   p50 "
          f"{np.percentile(vals,50):+.2f}   p90 {np.percentile(vals,90):+.2f}"
          f"   min {vals.min():+.2f}   max {vals.max():+.2f}")
    print(f"    {int((vals > 0).sum())} recording(s) need BOOST, "
          f"{int((vals < 0).sum())} need CUT")
    if a.dry_run:
        return 0

    os.makedirs(a.out, exist_ok=True)
    n_scaled = 0
    worst_db = 0.0
    done = 0
    for key, fs in groups.items():
        gain = 10.0 ** (curves[key] / 20.0)
        for f in fs:
            sr_i, x = read_wav(os.path.join(a.dir, f))
            y = apply_curve(x, sr_i, freq, gain)
            # ⚠ PER-FILE HEADROOM, NOT A HARD CLIP. Clipping a sample inside a
            # fricative manufactures exactly the harshness this exists to
            # remove, so scale by the smallest factor that fits instead.
            pk = np.abs(y).max()
            if pk > 32767.0:
                s = 32767.0 / pk
                y *= s
                n_scaled += 1
                worst_db = min(worst_db, 20.0 * np.log10(s))
            write_wav(os.path.join(a.out, f), sr_i, np.rint(y))
            done += 1
            if done % 400 == 0:
                print(f"    filtered {done}/{len(src)}")
    print(f"  filtered {done} file(s); {n_scaled} scaled for headroom, "
          f"worst {worst_db:+.2f} dB, 0 clipped")

    n_link = 0
    for f in sorted(os.listdir(a.dir)):
        if f in srcset:
            continue
        s, d = os.path.join(a.dir, f), os.path.join(a.out, f)
        if os.path.exists(d):
            continue
        try:
            os.link(s, d)
        except OSError:
            shutil.copy2(s, d)
        n_link += 1
    print(f"  carried {n_link} unfiltered file(s) across (hardlinked)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
