#!/usr/bin/env python3
"""Give phrase-final phones back the audio the aligner labelled as silence.

`vb_finalcut.py` established the defect acoustically: 20-60 ms past the
boundary MFA drew at the end of a phrase, final /Z/ still carries high-band
energy at **76x the recording's own silence floor** and final /S/ at 63x, while
the control -- final sonorants, which the aligner reports as correctly
LENGTHENED -- sits at 1.0-1.4x, i.e. real silence. MFA stops a fading sibilant
early and calls the tail silence. The build then cuts the unit there, so every
phrase-final sibilant in the inventory is a fragment: /Z/ runs 34.3 ms
phrase-finally against 62.2 ms medially, and the render clips "inches",
"villages", "degrees", "windows".

The rule here is acoustic, not a phone list: walk forward from the boundary
while the high-band RMS stays above `--k` times the recording's silence floor,
and move the boundary to where it drops. Applied to EVERY phrase-final phone,
so sonorants are a control inside the tool itself -- they must extend by
essentially nothing, and the report says whether they did.

⚠ Score the result with `align_durcmp.py <good_tg> <new_tg>` before building.
An aligner change that wrecks the voice still verifies 42/0
([[project_swi_model_wrecks_boundaries]]).

    py vb_finalfix.py --out /home/wags/ctmp/donnast2_tg8_arpacanon_flat_fin
"""
import argparse
import os
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from vb_finallen import tiers                        # noqa: E402
from vb_finalcut import (hi_rms, silence_floor, OBSTRUENT,  # noqa: E402
                         VOWEL,
                         SONORANT)

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

AUDIO = Path(r"/home/wags/Documents/Speechify/reveng/en-US/donnast2"
             r"/output/audio")
STEP = 0.005
WIN = 0.020
LOOK = 0.010


def write_tg(path, xmin, xmax, order):
    """Praat long format, the shape vb_io.c's scanner expects."""
    L = ['File type = "ooTextFile"', 'Object class = "TextGrid"', "",
         f"xmin = {xmin} ", f"xmax = {xmax} ", "tiers? <exists> ",
         f"size = {len(order)} ", "item []: "]
    for ti, (name, iv) in enumerate(order, 1):
        L += [f"    item [{ti}]:",
              '        class = "IntervalTier" ',
              f'        name = "{name}" ',
              f"        xmin = {xmin} ",
              f"        xmax = {xmax} ",
              f"        intervals: size = {len(iv)} "]
        for k, (a, b, t) in enumerate(iv, 1):
            L += [f"        intervals [{k}]:",
                  f"            xmin = {a:.6f} ",
                  f"            xmax = {b:.6f} ",
                  f'            text = "{t}" ']
    Path(path).write_text("\n".join(L) + "\n", encoding="utf-8")


def one(args):
    tg_path, outdir, k_thr, max_ext, min_sil, classes, wav_dir = args
    import soundfile as sf
    stem = Path(tg_path).stem
    out = Path(outdir) / f"{stem}.TextGrid"
    t = tiers(tg_path)
    words = list(t.get("words") or [])
    phones = list(t.get("phones") or [])
    if not words or not phones:
        return None
    wav = Path(wav_dir) / f"{stem}.wav"
    if not wav.is_file():
        write_tg(out, 0.0, max(words[-1][1], phones[-1][1]),
                 [("words", words), ("phones", phones)])
        return ("nowav", stem, [])
    x, sr = sf.read(str(wav), dtype="float64", always_2d=False)
    if x.ndim > 1:
        x = x.mean(axis=1)

    thr = k_thr * silence_floor(x, sr, words)

    # phrase-final word ends: a non-empty word whose successor is silence
    ends = {}
    for i, (_wa, wb, txt) in enumerate(words):
        if not txt.strip():
            continue
        nxt = words[i + 1] if i + 1 < len(words) else None
        if nxt is None or not nxt[2].strip():
            # room available before the next real sound
            lim = nxt[1] - min_sil if nxt is not None else (
                len(x) / sr - min_sil)
            ends[round(wb, 6)] = (i, lim)

    moved, log = {}, []
    for pi, (pa, pb, ph) in enumerate(phones):
        ph = ph.strip()
        if not ph or ph in ("sil", "sp", "spn"):
            continue
        key = round(pb, 6)
        if key not in ends:
            continue
        base = "".join(c for c in ph if not c.isdigit())
        # ⛔ OBSTRUENTS ONLY. Extending "every phrase-final phone and let the
        # energy decide" is not self-limiting enough: measured, phrase-final
        # VOWELS sit at 1.2x the silence floor and sonorants at 0.9x -- they
        # were never truncated -- yet the walk still extended ~1,900 vowels
        # and 661 sonorants on their distribution tails, pulling breath into
        # the unit. That perturbed the DP path and cost a real regression by
        # ear on wisconsin_cdw ("driving" 85 -> 64 ms, "is" 43 -> 22).
        # Only the obstruents were shown to continue past the boundary:
        # Z 35.6x, S 14.1x, T 8.0x against a 0.9x control.
        if base not in classes:
            continue
        _wi, lim = ends[key]
        cap = min(pb + max_ext, lim)
        if cap <= pb:
            continue
        # ⚠ LOOK AHEAD, do not measure at the cursor. A window starting at
        # t still holds the sound's own decay, so the walk creeps forward
        # through it and extends phones that were never truncated -- the
        # sonorant control came back at 39 ms mean instead of ~0, which is
        # the tool inventing frication out of a fading /n/.
        t_end = pb
        while t_end + STEP <= cap:
            i0 = int((t_end + LOOK) * sr)
            i1 = int((t_end + LOOK + WIN) * sr)
            if i1 > x.size:
                break
            if hi_rms(x[i0:i1], sr) <= thr:
                break
            t_end += STEP
        if t_end > pb + 1e-9:
            moved[key] = t_end
            base = "".join(c for c in ph if not c.isdigit())
            log.append((base, (t_end - pb) * 1000.0))

    if moved:
        for tier in (words, phones):
            for i in range(len(tier)):
                aa, bb, tt = tier[i]
                nb = moved.get(round(bb, 6))
                if nb is not None and tt.strip():
                    tier[i] = (aa, nb, tt)
                    if i + 1 < len(tier) and not tier[i + 1][2].strip():
                        na, nab, nat = tier[i + 1]
                        tier[i + 1] = (nb, nab, nat)
    write_tg(out, 0.0, max(words[-1][1], phones[-1][1]),
             [("words", words), ("phones", phones)])
    return ("ok", stem, log)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tg", default=r"/home/wags/ctmp/donnast2_tg8_arpacanon_flat")
    ap.add_argument("--out", default=r"/home/wags/ctmp/donnast2_tg8_arpacanon_flat_fin")
    ap.add_argument("--k", type=float, default=4.0,
                    help="stop when high-band RMS falls to k x silence floor "
                         "(final sonorants measure 1.0-1.4x, final /Z/ 76x)")
    ap.add_argument("--classes", choices=("obstruent", "all"),
                    default="obstruent",
                    help="obstruent = the only class shown to continue past "
                         "the boundary; all = also vowels/sonorants, which "
                         "measured at the silence floor and regressed a build")
    ap.add_argument("--max-ext", type=float, default=0.120)
    ap.add_argument("--min-sil", type=float, default=0.030)
    ap.add_argument("--wav-dir", default=str(AUDIO),
                    help="where the audio lives. ⛔ NOT optional for a batch "
                         "staged outside the shipped tree: the default is the "
                         "shipped audio dir, a stem it cannot find is counted "
                         "'nowav' and SKIPPED, and the run then reports "
                         "'nothing extended' and exits 0. A whole 3,175-file "
                         "batch shipped unrepaired that way once.")
    ap.add_argument("--workers", type=int, default=min(24, os.cpu_count() or 8))
    a = ap.parse_args()

    files = sorted(Path(a.tg).glob("*.TextGrid"))
    Path(a.out).mkdir(parents=True, exist_ok=True)
    classes = (OBSTRUENT if a.classes == "obstruent"
               else OBSTRUENT | SONORANT | VOWEL)
    jobs = [(str(f), a.out, a.k, a.max_ext, a.min_sil, classes, a.wav_dir)
            for f in files]
    log, tally = [], {}
    with ProcessPoolExecutor(max_workers=a.workers) as ex:
        for r in ex.map(one, jobs, chunksize=8):
            if r is None:
                continue
            tag, _stem, lg = r
            tally[tag] = tally.get(tag, 0) + 1
            log.extend(lg)
    print(f"{len(files)} TextGrids -> {a.out}   {tally}")
    # ⛔ FAIL LOUD. Skipping every file for want of audio used to print
    # "nothing extended" and exit 0, which is indistinguishable from "the
    # corpus needed no repair" and shipped an unrepaired batch.
    nowav = tally.get("nowav", 0)
    if nowav:
        print(f"⛔ {nowav} of {len(files)} had NO AUDIO under {a.wav_dir} "
              f"and were copied through unrepaired.")
        if nowav >= 0.5 * max(len(files), 1):
            print("   That is most of the batch -- --wav-dir is wrong.")
            return 2
    if not log:
        print("nothing extended")
        return 0
    ext = np.array([m for _p, m in log])
    print(f"\n{len(log):,} phrase-final phones extended, "
          f"mean {ext.mean():.1f} ms, median {np.median(ext):.1f}, "
          f"max {ext.max():.1f}")
    by = {}
    for p, m in log:
        by.setdefault(p, []).append(m)
    ob = [m for p, v in by.items() if p in OBSTRUENT for m in v]
    so = [m for p, v in by.items() if p in SONORANT for m in v]
    print(f"  obstruents      n={len(ob):<6d} mean "
          f"{np.mean(ob) if ob else 0:.1f} ms")
    print(f"  sonorants [ctl] n={len(so):<6d} mean "
          f"{np.mean(so) if so else 0:.1f} ms  "
          f"<- must be small; they were not truncated")
    print("\n  per phone (top 12 by count):")
    for p, v in sorted(by.items(), key=lambda kv: -len(kv[1]))[:12]:
        print(f"    {p:<4s} n={len(v):<6d} mean {np.mean(v):>6.1f} ms  "
              f"median {np.median(v):>6.1f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
