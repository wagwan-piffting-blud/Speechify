#!/usr/bin/env python3
"""How far does F0 jump ACROSS a join, against how far it moves anyway?

"Melbourne" shifts pitch in the middle of the word. That is a seam artefact,
and until now nothing measured it -- every pitch number on this project has
been about selection or about a whole word.

⭐⭐ THE CONTROL IS FREE AND IT CANNOT BE FAKED. The engine emits units in
RUNS: a run is several consecutive uids taken from one recording, contiguous
in that recording's audio. So inside a run, a unit boundary is a boundary in
REAL SPEECH, carried through the identical decode/WSOLA/overlap-add path as
every other boundary. Between runs is a genuine concatenation.

    within-run boundary   the floor -- real speech is not perfectly smooth
    between-run boundary  a join we made

If joins measure like within-run boundaries there is no discontinuity problem
and the ear is hearing something else. If they do not, the gap IS the defect,
in semitones, per word.

⚠ Both sides must be voiced or the comparison is meaningless -- an unvoiced
stop beside a vowel gives an F0 jump of nothing at all. Boundaries without
voicing on both sides are dropped, from BOTH populations equally
([[feedback_filter_both_arms_identically]]).

    py vb_seamf0.py --voice /home/wags/ctmp/crsmara_syl_a --voice jill \\
        --textfile ..\\..\\..\\..\\examples\\nws_warning.txt --word melbourne
"""
import argparse
import os
import sys
from pathlib import Path

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from vb_durstat import Voice, render, SR       # noqa: E402
from vb_pitchcmp import f0_track               # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

WIN = 0.030          # how much audio either side of the boundary to average


def boundaries(units, t, hz, win=WIN):
    """[(is_join, delta_st, word, left_phone, right_phone, time)] per boundary.

    Position comes from the run-corrected durations accumulated in order, not
    from the raw `out` field -- inside a run that field collapses to the run
    start whenever local_pos restarts across an indx split.
    """
    pos, tt = [], 0.0
    for u in units:
        pos.append(tt)
        tt += u["ms"] / 1000.0
    out = []
    for i in range(len(units) - 1):
        a, b = units[i], units[i + 1]
        if a["phone"] == "pau" or b["phone"] == "pau":
            continue
        bnd = pos[i + 1]
        lm = (t >= bnd - win) & (t < bnd)
        rm = (t >= bnd) & (t < bnd + win)
        if lm.sum() < 3 or rm.sum() < 3:
            continue
        lo, hi = float(np.median(hz[lm])), float(np.median(hz[rm]))
        # a run is `run` consecutive uids; the last one of a run is followed
        # by a real concatenation.
        is_join = (b["uid"] != a["uid"] + 1)
        out.append((is_join, 12.0 * np.log2(hi / lo), a["word"],
                    a["phone"], b["phone"], bnd))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", action="append", required=True)
    ap.add_argument("--textfile", action="append", required=True)
    ap.add_argument("--word", default=None, help="dump this word's seams")
    ap.add_argument("--vocab", default=r"/home/wags/Documents/Speechify"
                                       r"/reveng/en-US/donnast2/output/audio",
                    help="corpus .txt dir; splits seams by whether she ever "
                         "said the word. 'melbourne' occurs 0 times, so it "
                         "can only be spliced phone by phone")
    ap.add_argument("--work", default=r"/home/wags/ctmp/durwork/seam")
    a = ap.parse_args()

    texts = [(Path(p).stem, Path(p).read_text(encoding="utf-8",
                                              errors="replace"))
             for p in a.textfile]
    print(f"{'arm':<20s} {'joins':>7s} {'|dst| med':>10s} {'p90':>7s} "
          f"{'within-run':>11s} {'p90':>7s} {'ratio':>7s}")
    print("-" * 74)
    keep = {}
    for spec in a.voice:
        v = Voice(spec)
        rows, dur = [], 0.0
        for stem, txt in texts:
            r = render(v, txt, a.work, f"s_{v.label}_{stem}")
            t, hz = f0_track(os.path.join(a.work, f"s_{v.label}_{stem}.wav"))
            rows += boundaries(r["units"], t, hz)
            dur += r["total_ms"] / 1000.0
            keep[(v.label, stem)] = (r, t, hz)
        j = np.abs([d for isj, d, *_ in rows if isj])
        w = np.abs([d for isj, d, *_ in rows if not isj])
        if j.size < 5 or w.size < 5:
            print(f"{v.label:<20s} too few boundaries "
                  f"(join {j.size}, within {w.size})")
            continue
        print(f"{v.label:<20s} {j.size:>7d} {np.median(j):>10.2f} "
              f"{np.percentile(j,90):>7.2f} {np.median(w):>11.2f} "
              f"{np.percentile(w,90):>7.2f} "
              f"{np.median(j)/max(np.median(w),1e-9):>7.2f}")
        keep[v.label] = rows
        keep[("rows", v.label)] = rows
        # ⚠ A SMALLER MEDIAN IS NOT AUTOMATICALLY BETTER. An arm can lower it
        # by choosing SHORTER runs -- more seams, each gentler. Rate metrics
        # price that honestly: seams per second, and audible ones per second.
        if dur > 0:
            big = int((j > 2.0).sum())
            keep[("rate", v.label)] = (j.size / dur, big / dur,
                                       float(j.sum()) / dur, dur)

    print(f"\nSEAM RATE -- per second of speech, so 'more but gentler' cannot "
          f"hide")
    print(f"  {'arm':<20s} {'seams/s':>9s} {'>2 st /s':>10s} "
          f"{'total st/s':>11s} {'speech s':>9s}")
    for spec in a.voice:
        v = Voice(spec)
        r = keep.get(("rate", v.label))
        if r:
            print(f"  {v.label:<20s} {r[0]:>9.2f} {r[1]:>10.3f} "
                  f"{r[2]:>11.2f} {r[3]:>9.1f}")

    # -- did she ever SAY the word? ------------------------------------------
    vocab = set()
    for p in Path(a.vocab).glob("*.txt"):
        for tok in p.read_text(encoding="utf-8", errors="replace").split():
            t = tok.strip(".,!?;:()[]\"'").lower()
            if t:
                vocab.add(t)
    print(f"\nSEAMS BY COVERAGE -- corpus vocabulary {len(vocab):,} word types")
    print(f"  {'arm':<20s} {'in-corpus':>20s} {'never said':>20s}")
    for spec in a.voice:
        v = Voice(spec)
        rows = keep.get(("rows", v.label))
        if not rows:
            continue
        seen = np.abs([d for isj, d, w, *_ in rows
                       if isj and w.lower() in vocab])
        oov = np.abs([d for isj, d, w, *_ in rows
                      if isj and w.lower() not in vocab])
        if seen.size < 5 or oov.size < 5:
            continue
        print(f"  {v.label:<20s} "
              f"{np.median(seen):>8.2f} st (n={seen.size:<4d}) "
              f"{np.median(oov):>8.2f} st (n={oov.size:<4d})")
    return _tail(a, keep)


def _tail(a, keep):

    if a.word:
        print(f"\nseams inside {a.word!r} "
              f"(J = a join we made, . = inside one recording)")
        for spec in a.voice:
            v = Voice(spec)
            for stem, _txt in texts:
                r, t, hz = keep[(v.label, stem)]
                w = next((q for q in r["words"]
                          if q["word"].lower() == a.word.lower()), None)
                if w is None:
                    continue
                print(f"\n  {v.label} :: {stem}")
                pos, tt = {}, 0.0
                for u in r["units"]:
                    pos[id(u)] = tt
                    tt += u["ms"] / 1000.0
                for i, u in enumerate(w["units"]):
                    b = pos[id(u)]
                    m = (t >= b) & (t < b + u["ms"] / 1000.0)
                    f = f"{np.median(hz[m]):5.0f} Hz" if m.sum() else "unvoiced"
                    prev = w["units"][i - 1] if i else None
                    mark = " " if prev is None else (
                        "J" if u["uid"] != prev["uid"] + 1 else ".")
                    print(f"    {mark} {u['phone']:<4s} uid {u['uid']:>7d} "
                          f"{u['ms']:>5.1f} ms  {f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
