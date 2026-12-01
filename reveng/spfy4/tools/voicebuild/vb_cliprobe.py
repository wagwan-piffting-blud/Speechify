#!/usr/bin/env python3
"""Dump a climate product and its transcript in full, to learn the template.

CRS composes the CLI narrative from the product's climate TABLE, deterministically:

    table       MAXIMUM  94   ... 105  1934 ... 91
    spoken      "Today's high temperature was 94 degrees. The normal high is
                 91. The record high is 105 degrees which was set in 1934."

So the numbers are recoverable from the authoritative table and only the
PHRASING has to be learned -- which the transcripts show directly. That is
strictly better than ASR for these recordings: verified figures, learned
wording, instead of a model's guess at both.

This prints whole pairs so the template can be read off rather than invented.

    python vb_cliprobe.py --n 2
    python vb_cliprobe.py --census
"""
import argparse
import os
import re
import sqlite3
import sys
from collections import Counter
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import BY_SPEAKER, DATA  # noqa: E402
import vb_sectmatch as SM  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

NAME = re.compile(r"^([a-z0-9]+)_(\d{14})_(.+)\.mp3$", re.I)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=2)
    ap.add_argument("--census", action="store_true")
    ap.add_argument("--code", default="CLI")
    ap.add_argument("--chars", type=int, default=2600)
    a = ap.parse_args()

    con = sqlite3.connect(f"file:{DATA/'wayback.sqlite'}?mode=ro", uri=True)
    pid_of, pil_of = {}, {}
    for office, stem, timestamp, pid, pil in con.execute(
            "SELECT office, stem, timestamp, product_id, pil FROM texts"):
        k = ((office or "").lower(), str(timestamp), stem)
        if pid:
            pid_of[k] = pid
        if pil:
            pil_of[k] = pil
    con.close()
    iem = SM.iem_index()

    if a.census:
        # Which product families does she actually read, and how often?
        fam = Counter()
        for p in sorted((Path(BY_SPEAKER) / "donna").glob("*.mp3")):
            m = NAME.match(p.name)
            if not m:
                continue
            stem = m.group(3)
            fam[stem[3:6].upper() if len(stem) >= 6 else "?"] += 1
        print("Donna's recordings by stem product code:")
        for k, v in fam.most_common(20):
            print(f"  {k:<6s} {v:4d}")
        return 0

    shown = 0
    for p in sorted((Path(BY_SPEAKER) / "donna").glob("*.mp3")):
        m = NAME.match(p.name)
        if not m:
            continue
        office, timestamp, stem = m.group(1).lower(), m.group(2), m.group(3)
        if a.code.upper() not in stem.upper():
            continue
        pid = pid_of.get((office, timestamp, stem))
        body = iem.get(pid) if pid else None
        heard = SM.whisper_text(office, timestamp, stem)
        if not body or not heard:
            continue
        shown += 1
        print("=" * 78)
        print(f"{office}/{stem}  {pid}")
        print("--- PRODUCT " + "-" * 64)
        print(body[:a.chars])
        print("--- HEARD " + "-" * 66)
        print(heard[:2000])
        if shown >= a.n:
            break
    if not shown:
        print(f"no {a.code} pairs with both product and transcript",
              file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
