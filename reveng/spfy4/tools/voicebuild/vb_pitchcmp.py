#!/usr/bin/env python3
"""Word-by-word pitch CONTOUR, several arms on the same text, ear-checkable.

The ear says the accent on "the NAtional weather service" is right in
`__OLD__/crsmaraP10` and only partly right now: the /ae/ should sit higher.
That is a claim about a relative contour, and it must be measured as one --
absolute F0 is dominated by which units happened to be picked and by the
speaker, so two arms can differ by a semitone everywhere and mean nothing.

Everything here is reported in SEMITONES RELATIVE TO THE ARM'S OWN MEDIAN over
the same utterance, so a uniform pitch shift cancels and only the SHAPE is
compared. Words are named by the FE (`SPFY_ETAGS_DUMP` + word events), per
[[project_render_labels_from_fe]], never by text.split().

⚠ Read [[project_f0_bytes_gate_the_join_cost]] first: the vendor's f0 bytes
are a POSITIONAL code, not measured hertz. This measures the ACOUSTIC f0 of
the rendered wav, which is the thing the ear hears, and says nothing directly
about what is stored.

    py vb_pitchcmp.py --voice /home/wags/ctmp/crsmara_ob --voice /home/wags/ctmp/crsmara_drop_f0 \\
        --voice ..\\..\\..\\en-US\\__OLD__\\crsmaraP10 --words national,weather \\
        --text "THE NATIONAL WEATHER SERVICE IN MELBOURNE HAS ISSUED A TORNADO WARNING FOR..."
"""
import argparse
import os
import sys
from bisect import bisect_right

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from vb_durstat import Voice, render, SR      # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def f0_track(wav, floor=75.0, ceil=350.0):
    """(times, hz) with unvoiced frames dropped, from Praat's autocorrelation."""
    import parselmouth
    snd = parselmouth.Sound(str(wav))
    p = snd.to_pitch(time_step=0.005, pitch_floor=floor, pitch_ceiling=ceil)
    hz = p.selected_array["frequency"]
    t = p.xs()
    m = hz > 0
    return t[m], hz[m]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", action="append", required=True)
    ap.add_argument("--text", required=True)
    ap.add_argument("--words", default=None,
                    help="comma list; default every word")
    ap.add_argument("--work", default=r"/home/wags/ctmp/durwork/pitch")
    a = ap.parse_args()

    want = ({w.strip().lower() for w in a.words.split(",")}
            if a.words else None)
    arms = []
    for spec in a.voice:
        v = Voice(spec)
        r = render(v, a.text, a.work, f"pc_{v.label}")
        wav = os.path.join(a.work, f"pc_{v.label}.wav")
        t, hz = f0_track(wav)
        if hz.size < 10:
            print(f"{v.label}: no voiced frames")
            continue
        med = float(np.median(hz))
        st = 12.0 * np.log2(hz / med)
        arms.append((v, r, t, hz, st, med))

    print(f"text: {a.text[:78]!r}")
    print("semitones relative to each arm's OWN median F0 over this "
          "utterance\n")
    print(f"  {'word':<16s} " + "".join(
        f"{v.label[:15]:>17s}" for v, *_ in arms))
    print(f"  {'':16s} " + "".join(f"{'peak / mean':>17s}" for _ in arms))
    print("  " + "-" * (17 + 17 * len(arms)))

    # ⛔ Word position comes from the run-corrected durations accumulated in
    # order, NOT from `out`. Inside a run that field collapses to the run
    # start whenever local_pos restarts across an indx split, so a window
    # built from it drifts and can land on a neighbouring word.
    starts = {}
    for v, r, t, hz, st, med in arms:
        acc, m = 0.0, {}
        for u in r["units"]:
            m[id(u)] = acc
            acc += u["ms"] / 1000.0
        starts[v.label] = m

    base = arms[0][1]
    for w in base["words"]:
        if want is not None and w["word"].lower() not in want:
            continue
        cells = []
        for v, r, t, hz, st, med in arms:
            ww = next((q for q in r["words"] if q["idx"] == w["idx"]), None)
            if ww is None or not ww["units"]:
                cells.append(f"{'-':>17s}")
                continue
            t0 = starts[v.label][id(ww["units"][0])]
            t1 = t0 + ww["ms"] / 1000.0
            m = (t >= t0) & (t < t1)
            if m.sum() < 2:
                cells.append(f"{'unvoiced':>17s}")
                continue
            cells.append(f"{st[m].max():>+8.2f} /{st[m].mean():>+7.2f}")
        print(f"  {w['word'][:16]:<16s} " + "".join(cells))

    print("\n  median F0 per arm: " + "  ".join(
        f"{v.label}={med:.1f} Hz" for v, _r, _t, _hz, _st, med in arms))
    return 0


if __name__ == "__main__":
    sys.exit(main())
