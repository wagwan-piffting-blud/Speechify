#!/usr/bin/env python3
"""Repair the SYSTEMATIC transcription errors, which voting cannot reach.

The ensemble was a genuine negative: no weighting of four systems beat large-v3
alone (10.1% phone error), because the CTC models sit at 18-19% and voting them
in costs more than their independence gains.

But the error the CTC model caught is not random, it is systematic and known:

    audio   "...wheeling DOT TODAY mostly sunny..."
    whisper "...Wheeling. Today, mostly sunny..."

CRS text is written `.TODAY...`, `.TONIGHT...`, and the engine SPEAKS the
leading period as the word "dot". Whisper's language model, correctly for
ordinary English, renders it as punctuation -- deleting a word that is
acoustically present, several times per recording. A rule fixes that for every
recording at once, where a vote fixes it only where a weaker system happened to
win.

⚠ Not every period is spoken. A sentence-final period is punctuation. The
spoken ones precede a CRS PERIOD LABEL, which is a closed set, so the rule is
narrow by construction rather than by threshold.

Measured against the FE's own phone stream, so the claim is checkable.

    python vb_crsnorm.py --model large-v3
"""
import argparse
import json
import os
import re
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import DATA, REPO  # noqa: E402
import vb_fe  # noqa: E402
from vb_asrper import edit_rate  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

# The closed set of CRS forecast-period labels that a spoken "dot" precedes.
PERIODS = (r"today|tonight|tomorrow|this\s+afternoon|this\s+morning|"
           r"this\s+evening|rest\s+of\s+today|rest\s+of\s+tonight|overnight|"
           r"monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
           r"mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun|"
           r"early\s+this|late\s+this|synopsis|discussion")
DOT_RE = re.compile(r"\.\s*(?=(" + PERIODS + r")\b)", re.I)
# Whisper also writes the run-on form "Wheeling.Today".
GLUE_RE = re.compile(r"(?<=[a-z])\.(?=[A-Z])")


def crs_normalize(text):
    """Restore the spoken 'dot' before CRS period labels."""
    if not text:
        return text
    t = GLUE_RE.sub(". ", text)
    return DOT_RE.sub(" dot ", t)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="large-v3")
    ap.add_argument("--voice", default="jillrt")
    a = ap.parse_args()

    src = DATA / f"vb_asrceiling_{a.model.replace('.','_')}.json"
    rows = json.loads(src.read_text(encoding="utf-8"))
    rdir = REPO / "reveng" / "en-US" / a.voice / "output" / "render"
    vcf = str(REPO / "en-US" / "jill" / "jill.vcf")

    refs = []
    for r in rows:
        refs.append([p for p in vb_fe.parse_block(
            (rdir / f"{r['stem']}.fe").read_text(encoding="utf-8",
                                                 errors="replace"),
            keep_pau=True) if p is not vb_fe.BREAK])

    def score(texts):
        bodies = vb_fe.host_bodies(texts, vcf)
        v = []
        for ref, body in zip(refs, bodies):
            if not ref:
                continue
            hyp = [p for p in vb_fe.parse_block(body or "", keep_pau=True)
                   if p is not vb_fe.BREAK]
            v.append(edit_rate(ref, hyp))
        return np.array(v)

    raw = [r["hyp"] for r in rows]
    fixed = [crs_normalize(t) for t in raw]
    n_changed = sum(1 for x, y in zip(raw, fixed) if x != y)
    p0, p1 = score(raw), score(fixed)
    print(f"{len(rows)} recordings, {n_changed} touched by the rule "
          f"({100.0*n_changed/max(len(rows),1):.0f}%)\n")
    print(f"  {'text':<16s} {'median PER':>11s} {'mean':>7s} {'p90':>7s}")
    print(f"  {'as transcribed':<16s} {100*np.median(p0):10.1f}% "
          f"{100*p0.mean():6.1f}% {100*np.percentile(p0,90):6.1f}%")
    print(f"  {'crs-normalised':<16s} {100*np.median(p1):10.1f}% "
          f"{100*p1.mean():6.1f}% {100*np.percentile(p1,90):6.1f}%")
    d = np.median(p1) - np.median(p0)
    print(f"\n  change: {100*d:+.1f}pp median  "
          f"({'better' if d < 0 else 'WORSE' if d > 0 else 'no change'})")
    only = [(i, x) for i, (x, y) in enumerate(zip(raw, fixed)) if x != y]
    if only:
        sel = np.array([i for i, _x in only if i < len(p0)])
        if sel.size:
            print(f"  on the {sel.size} touched: "
                  f"{100*np.median(p0[sel]):.1f}% -> "
                  f"{100*np.median(p1[sel]):.1f}%")
        i, x = only[0]
        print(f"\n  example:\n    before {x[:110]}\n    after  "
              f"{fixed[i][:110]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
