#!/usr/bin/env python3
"""Audit Donna's alignments BEFORE building anything from them.

This is the check that would have caught the jillrt disaster on day one. There,
55% of recordings had a TextGrid whose phone stream disagreed with the FE
because the .lab files were truncated, and every unit cut from them carried a
label describing different audio. The QC of the day hid it by discarding its
own failures.

So the same three questions are asked of Donna, per recording and by ROUTE --
because the routes differ in text quality by construction and a single pooled
number would hide that:

    match rate  fraction of FE phones the alignment pairs with a TextGrid
                segment carrying the same phone after normalisation
    count gap   len(fe) - len(textgrid)
    missing     which recordings MFA could not align at all

⚠ Nothing here excludes a recording. It reports which ones carry weak labels so
the decision is informed rather than silent.

    python vb_donna_align_audit.py
"""
import argparse
import json
import os
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import DATA, REPO  # noqa: E402
import vb_fe  # noqa: E402
from vb_build1 import phone_tier, align, SILENCE, PHONE_NORM  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def norm(p):
    p = "".join(c for c in p.lower() if not c.isdigit())
    return PHONE_NORM.get(p, p)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", default="donnart")
    a = ap.parse_args()

    root = REPO / "reveng" / "en-US" / a.voice / "output"
    wdir, gdir = root / "audio", root / "audio_tg"
    man = json.loads(
        (DATA / "vb_donna_manifest.json").read_text(encoding="utf-8"))
    print(f"{len(man)} recordings in the manifest")

    by_route = defaultdict(list)
    missing = defaultdict(int)
    for m in man:
        s = m["stem"]
        fe_p, tg_p = wdir / f"{s}.fe", gdir / f"{s}.TextGrid"
        if not fe_p.is_file():
            missing["no .fe"] += 1
            continue
        if not tg_p.is_file():
            missing[f"no TextGrid ({m['route']})"] += 1
            continue
        fe = [p for p in vb_fe.parse_block(
            fe_p.read_text(encoding="utf-8", errors="replace"), keep_pau=True)
            if p is not vb_fe.BREAK]
        tg = [(x, y, "pau" if lab.strip().lower() in SILENCE else lab)
              for x, y, lab in phone_tier(tg_p)]
        if not fe or not tg:
            missing["empty stream"] += 1
            continue
        pairs = align(fe, tg)
        ok = sum(1 for fi, mi in pairs if norm(fe[fi]) == norm(tg[mi][2]))
        by_route[m["route"]].append((ok / len(fe), len(fe), len(tg)))

    print(f"\n  {'route':<14s} {'n':>5s} {'median':>8s} {'p10':>7s} "
          f"{'<0.90':>7s} {'fe phones':>10s}")
    allv = []
    for route in sorted(by_route):
        v = np.array([x[0] for x in by_route[route]])
        ph = sum(x[1] for x in by_route[route])
        allv.extend(v.tolist())
        print(f"  {route:<14s} {v.size:5d} {np.median(v):8.3f} "
              f"{np.percentile(v,10):7.3f} "
              f"{100.0*np.mean(v < 0.90):6.1f}% {ph:10,d}")
    if allv:
        v = np.array(allv)
        print(f"  {'ALL':<14s} {v.size:5d} {np.median(v):8.3f} "
              f"{np.percentile(v,10):7.3f} {100.0*np.mean(v < 0.90):6.1f}%")
        print(f"\n  jillrt for comparison: median 0.859 BEFORE the fix "
              f"(55% below 0.90) -> that build was destroyed")
    if missing:
        print("\n  not auditable:")
        for k, n in sorted(missing.items(), key=lambda kv: -kv[1]):
            print(f"    {k:<28s} {n:4d}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
