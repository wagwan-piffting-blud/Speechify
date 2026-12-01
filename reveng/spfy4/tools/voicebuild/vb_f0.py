#!/usr/bin/env python3
"""Per-recording F0 tracks, one value per millisecond, cached beside the render.

`f0_start` / `f0_end` / `f0_mid` are bytes in the unit record and the shipped
voices make their scale obvious: Tom's non-zero values cluster at 116-119 and
Jill's at 128-131, against measured speaking F0 of ~114 Hz and a higher female
voice. They are **Hz, clamped to a byte**, with 0 meaning unvoiced -- 74-84%
of units are non-zero, which is about the voiced fraction of running speech.

Leaving them at 0 is not neutral: the selector's ABS_F0_WEIGHT term and the
F0-continuity check at joins both read them, so an all-zero table quietly
removes pitch from unit selection entirely.

The track is stored at 1 ms resolution so a unit's value is a direct index by
`local_pos`, matching how the existing pipeline samples it.

    python vb_f0.py --bench          # time the extractors, pick one
    python vb_f0.py --select <json>  # cache tracks for a selection
"""
import argparse
import json
import os
import sys
import time
import wave
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import DATA, REPO  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

RENDER = REPO / "reveng" / "en-US" / "jillrt" / "output" / "render"
# Speech F0 bounds. 8 kHz telephony speech and a byte-wide field make
# anything outside this meaningless anyway.
F0_MIN, F0_MAX = 60.0, 255.0


def read_pcm(path):
    with wave.open(str(path)) as w:
        sr = w.getframerate()
        x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")
    return x.astype(np.float64) / 32768.0, sr


def track_harvest(x, sr, lo=None, hi=None):
    import pyworld as pw
    f0, _t = pw.harvest(x, sr, frame_period=1.0,
                        f0_floor=lo or F0_MIN, f0_ceil=hi or F0_MAX)
    return f0


def track_dio(x, sr, lo=None, hi=None):
    import pyworld as pw
    f0, t = pw.dio(x, sr, frame_period=1.0,
                   f0_floor=lo or F0_MIN, f0_ceil=hi or F0_MAX)
    return pw.stonemask(x, f0, t, sr)


def to_bytes(f0):
    """Hz -> u8, 0 = unvoiced. Clamped, because the field is one byte."""
    v = np.rint(f0).astype(np.int32)
    v[(v < F0_MIN) | (f0 <= 0)] = 0
    np.clip(v, 0, 255, out=v)
    return v.astype(np.uint8)


def _one(args):
    stem, wav, out, method, lo, hi = args
    try:
        x, sr = read_pcm(wav)
        if x.size < sr // 50:
            return stem, False
        f0 = (track_harvest(x, sr, lo, hi) if method == "harvest"
              else track_dio(x, sr, lo, hi))
        Path(out).write_bytes(to_bytes(f0).tobytes())
        return stem, True
    except Exception:                                   # noqa: BLE001
        return stem, False


def _wide_one(job):
    """One wide-pass track, for the range estimate. Module level so it can be
    sent to a process pool."""
    p, method = job
    try:
        x, sr = read_pcm(Path(p))
        if x.size < sr // 50:
            return None
        f0 = (track_harvest if method == "harvest" else track_dio)(
            x, sr, F0_MIN, F0_MAX)
        return f0[f0 > 0]
    except Exception:                                       # noqa: BLE001
        return None


def estimate_range(d, stems, method, n=120, workers=None):
    """Two-pass range: wide sweep, then bracket the speaker's own median.

    ⚠ A wide search octave-doubles. Measured against vendor Jill, whose own
    VIN F0 runs p5 120 / median 130 / p95 137: a 60-255 Hz search gave median
    186 and p95 228, and called 95% of units voiced against her 84%. Bracketing
    at median/1.6 .. median*1.6 is the standard fix and needs no per-voice
    constant.

    ⚠ THIS PASS IS THE EXPENSIVE HALF AND IT USED TO BE SERIAL. 120 wide-pass
    tracks with `harvest` over Donna's ~56 s recordings is ~10 minutes on one
    core, against ~66 s for the entire 304-recording main pass across 24. The
    sample and the arithmetic are unchanged -- only the scheduling -- so the
    range it returns is identical.
    """
    jobs = [(str(d / f"{s}.wav"), method) for s in stems[:n]
            if (d / f"{s}.wav").is_file()]
    workers = workers or min(24, os.cpu_count() or 4)
    with ProcessPoolExecutor(max_workers=workers) as ex:
        vals = [v for v in ex.map(_wide_one, jobs) if v is not None]
    if not vals:
        return F0_MIN, F0_MAX
    v = np.concatenate(vals)
    # ⚠ Do NOT anchor on the wide-pass MEDIAN: the wide pass is exactly what
    # octave-doubles, so its median is already pulled up (175 Hz measured on
    # Jill, whose true median is 130). Doubling inflates the upper tail and
    # leaves the FLOOR alone, so a low percentile is the robust anchor. The
    # ceiling is then set below 2x it, which excludes the doubled mode by
    # construction.
    anchor = float(np.percentile(v, 10))
    lo, hi = max(50.0, anchor / 1.4), min(500.0, anchor * 1.7)
    print(f"  wide-pass median {float(np.median(v)):.1f} Hz, p10 {anchor:.1f} "
          f"-> searching {lo:.0f}..{hi:.0f} Hz")
    # ⛔ FAIL LOUD when the estimate excludes real audio. The p10 anchor
    # assumes ONE register: it read 70..168 Hz over the multi-register pitch
    # batch, whose acoustic p95 is 205, and stored every high render 8.3 st
    # BELOW where it sounds -- erasing exactly the pitch variety that batch
    # exists to create, with no error anywhere downstream. Some of the excluded
    # tail is the doubled mode and always will be, so this is a warning and a
    # named remedy, not an abort.
    above = float((v > hi).mean())
    if above > 0.05:
        print(f"  ⛔ {100.0 * above:.1f}% of wide-pass frames sit ABOVE that "
              f"ceiling. On a single-register corpus that is the octave-\n"
              f"     doubled mode and the ceiling is right. On a multi-register"
              f" one it is real audio about to be\n"
              f"     tracked flat -- pass --f0-min/--f0-max explicitly and "
              f"verify with f0_clip_check.py.")
    return lo, hi


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=str(RENDER))
    # ⚠ OPT-IN. This defaulted to DATA/vb_selection.json, which lists the 2,400
    # stems of the jillrt RENDER corpus. Pointed at any other voice that file
    # exists, intersects nothing, and the tool prints "nothing to do" over a
    # directory full of wavs. Default to the directory you were given.
    ap.add_argument("--select", default=None,
                    help="JSON with an `ids` list; without it, every wav in "
                         "--dir")
    ap.add_argument("--method", choices=("harvest", "dio"), default="dio")
    # ⚠ Override the auto range for a corpus that spans registers on purpose.
    # Both must be given; half an override would silently pair a hand-set floor
    # with an estimated ceiling fitted to a distribution it no longer describes.
    ap.add_argument("--f0-min", type=float, default=None)
    ap.add_argument("--f0-max", type=float, default=None)
    ap.add_argument("--workers", type=int, default=min(24, os.cpu_count() or 4))
    ap.add_argument("--bench", action="store_true")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()

    d = Path(a.dir)
    sel = (json.loads(Path(a.select).read_text(encoding="utf-8"))["ids"]
           if a.select else sorted(p.stem for p in d.glob("*.wav")))
    have = sum(1 for s in sel if (d / f"{s}.wav").is_file())
    print(f"{d}\n  {len(sel):,} stems, {have:,} with a wav here")
    if not have:
        print("  ⛔ none of those stems name a wav in this directory",
              file=sys.stderr)
        return 1

    if a.bench:
        # ⚠ Time it before committing. harvest is the accurate one and dio +
        # stonemask the fast one; on hours of audio that difference decides
        # whether this is minutes or an afternoon.
        sample = sel[:12]
        for m in ("dio", "harvest"):
            t0 = time.time()
            dur = 0.0
            for s in sample:
                x, sr = read_pcm(d / f"{s}.wav")
                dur += x.size / sr
                (track_harvest if m == "harvest" else track_dio)(x, sr)
            el = time.time() - t0
            print(f"  {m:8s} {el:6.2f}s for {dur:6.1f}s audio "
                  f"({dur/max(el,1e-9):5.1f}x realtime, 1 core)")
        return 0

    if (a.f0_min is None) != (a.f0_max is None):
        print("  ⛔ give BOTH --f0-min and --f0-max, or neither",
              file=sys.stderr)
        return 1
    if a.f0_min is not None:
        lo, hi = a.f0_min, a.f0_max
        print(f"  range given explicitly: searching {lo:.0f}..{hi:.0f} Hz")
    else:
        lo, hi = estimate_range(d, sel, a.method, workers=a.workers)
    jobs = [(s, d / f"{s}.wav", d / f"{s}.f0", a.method, lo, hi) for s in sel
            if (d / f"{s}.wav").is_file()
            and (a.force or not (d / f"{s}.f0").is_file())]
    print(f"{len(jobs):,} recordings to track ({a.method})")
    if not jobs:
        print("nothing to do")
        return 0

    done = fail = 0
    t0 = time.time()
    with ProcessPoolExecutor(max_workers=a.workers) as ex:
        for fut in as_completed([ex.submit(_one, j) for j in jobs]):
            _s, ok = fut.result()
            done += 1
            fail += (not ok)
            if done % 500 == 0 or done == len(jobs):
                el = time.time() - t0
                print(f"  [{done:,}/{len(jobs):,}] {el:6.0f}s "
                      f"{done/max(el,1e-9):6.1f}/s  {fail} failed")
    print(f"\n{done-fail:,} tracked, {fail} failed in {time.time()-t0:.0f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
