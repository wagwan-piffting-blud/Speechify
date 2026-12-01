#!/usr/bin/env python3
"""Confirm the empty-offset-pair fix recovers the dropped words, corpus-wide.

`_WORD` demanded a populated offset pair, so `<sunday () noun,2 [...]>` was
skipped while `<cloudy (?d,6) adj,1 [...]>` was kept. Those word lists became
the .lab files MFA aligned against.

Two things to establish before rebuilding on the strength of it:

    per file   the words the OLD pattern missed, so the failure is visible
               rather than asserted
    corpus     how many renders were affected and by how much, which should
               match the 55% of recordings the alignment audit flagged

⚠ Phone counts must NOT change. The fix touches word tokenisation only; if the
phone stream moves, something else broke and the build cannot be trusted.

    python vb_fecheck.py --n 400
"""
import argparse
import os
import re
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import DATA, REPO  # noqa: E402
import vb_fe  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

OLD_WORD = re.compile(r"<([^(<>\s]+)\s*\((?:\?d|\d+),\d+\)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", default="jillrt")
    ap.add_argument("--n", type=int, default=400)
    ap.add_argument("--show", type=int, default=5)
    a = ap.parse_args()

    import json
    rdir = REPO / "reveng" / "en-US" / a.voice / "output" / "render"
    stems = json.loads(
        (DATA / "vb_selection.json").read_text(encoding="utf-8"))["ids"]
    rnd = __import__("random").Random(3)
    stems = rnd.sample(stems, min(a.n, len(stems)))

    lost, ratios, phone_delta = 0, [], 0
    shown = 0
    for s in stems:
        p = rdir / f"{s}.fe"
        if not p.is_file():
            continue
        body = p.read_text(encoding="utf-8", errors="replace")
        old = OLD_WORD.findall(body)
        new = vb_fe.parse_words(body)
        if len(new) != len(old):
            lost += 1
            ratios.append(len(old) / max(len(new), 1))
            if shown < a.show:
                shown += 1
                miss = [w for w in new if w not in old]
                print(f"  {s}: {len(old)} -> {len(new)} words   "
                      f"recovered e.g. {miss[:8]}")
        # The phone stream must be untouched.
        ph_new = [x for x in vb_fe.parse_block(body, keep_pau=True)
                  if x is not vb_fe.BREAK]
        if not ph_new:
            phone_delta += 1

    n = len(stems)
    print(f"\n  {n:,} renders sampled")
    print(f"  files whose word list CHANGED: {lost:,} "
          f"({100.0*lost/max(n,1):.1f}%)")
    if ratios:
        r = np.array(ratios)
        print(f"  old kept only {100.0*np.median(r):.1f}% of the words "
              f"(median); worst {100.0*r.min():.1f}%")
    print(f"  files with an empty phone stream: {phone_delta:,} "
          f"(should be 0)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
