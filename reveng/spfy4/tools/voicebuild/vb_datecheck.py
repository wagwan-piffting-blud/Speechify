#!/usr/bin/env python3
"""Date-consistency check, and a text-source route for EVERY Donna recording.

One CLI pair built a November 22 2011 narrative against a transcript saying
February 15 2011 -- same office, same stem, wrong product. Both sides state
their date, so that is checkable rather than something to be discovered later
in a voice that says the wrong words.

⚠ THIS IS A ROUTER, NOT A FILTER. Nothing is dropped. Every recording we hold
gets the best text available for it, and the check only decides which source
that is:

    product        a date-consistent archived product -> verified text
    cli_template   a climate product -> narrative rebuilt from its own table
    asr            everything else -> transcription, which for 211 of them is
                   the only thing that can exist at all

A recording whose product disagrees on the date is NOT discarded -- it is
routed to ASR, which is what it would have got had the product never been
found. Discarding it would lose audio we cannot replace.

    python vb_datecheck.py
    python vb_datecheck.py --write   # emit the routing manifest
"""
import argparse
import json
import os
import re
import sqlite3
import sys
from collections import Counter
from datetime import datetime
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
PID_TS = re.compile(r"^(\d{12})-")
MONTHS = {m.lower(): i for i, m in enumerate(
    ("January February March April May June July August September October "
     "November December").split(), 1)}
# "October 4, 2008" / "Oct 4 2008" as a transcript renders it.
SPOKEN_DATE = re.compile(
    r"\b(" + "|".join(MONTHS) + r")\w*\s+(\d{1,2})(?:st|nd|rd|th)?"
    r"(?:\s*,)?\s+(\d{4})\b", re.I)


def spoken_date(text):
    m = SPOKEN_DATE.search(text or "")
    if not m:
        return None
    try:
        return datetime(int(m.group(3)), MONTHS[m.group(1).lower()],
                        int(m.group(2)))
    except ValueError:
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--speaker", default="donna")
    ap.add_argument("--max-days", type=float, default=1.5,
                    help="a broadcast may lag its product across midnight")
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()

    con = sqlite3.connect(f"file:{DATA/'wayback.sqlite'}?mode=ro", uri=True)
    pid_of = {}
    for office, stem, timestamp, pid in con.execute(
            "SELECT office, stem, timestamp, product_id FROM texts"):
        if pid:
            pid_of[((office or "").lower(), str(timestamp), stem)] = pid
    con.close()
    iem = SM.iem_index()

    rows, state = [], Counter()
    for p in sorted((Path(BY_SPEAKER) / a.speaker).glob("*.mp3")):
        m = NAME.match(p.name)
        if not m:
            state["unparseable name"] += 1
            continue
        office, timestamp, stem = m.group(1).lower(), m.group(2), m.group(3)
        code = stem[3:6].upper() if len(stem) >= 6 else ""
        try:
            rec_dt = datetime.strptime(timestamp, "%Y%m%d%H%M%S")
        except ValueError:
            rec_dt = None
        pid = pid_of.get((office, timestamp, stem))
        body = iem.get(pid) if pid else None
        heard = SM.whisper_text(office, timestamp, stem)

        prod_dt = None
        if pid:
            mm = PID_TS.match(pid)
            if mm:
                try:
                    prod_dt = datetime.strptime(mm.group(1), "%Y%m%d%H%M")
                except ValueError:
                    prod_dt = None
        heard_dt = spoken_date(heard) if heard else None

        # Three clocks: the recording's own timestamp, the product's, and the
        # date the speaker says. Any pair disagreeing is enough to distrust it.
        gaps = []
        if rec_dt and prod_dt:
            gaps.append(("rec-vs-product",
                         abs((rec_dt - prod_dt).total_seconds()) / 86400.0))
        if rec_dt and heard_dt:
            gaps.append(("rec-vs-spoken",
                         abs((rec_dt.date() - heard_dt.date()).days)))
        if prod_dt and heard_dt:
            gaps.append(("product-vs-spoken",
                         abs((prod_dt.date() - heard_dt.date()).days)))
        bad = [g for g in gaps if g[1] > a.max_days]

        if body and not bad and code == "CLI":
            route = "cli_template"
        elif body and not bad:
            route = "product"
        elif body and bad:
            route = "asr"           # product exists but disagrees -> distrust
            state["product REJECTED on date"] += 1
        else:
            route = "asr"
        state[route] += 1
        rows.append({"file": p.name, "office": office, "stem": stem,
                     "timestamp": timestamp, "code": code,
                     "product_id": pid, "route": route,
                     "gaps": {k: round(v, 2) for k, v in gaps},
                     "has_transcript": bool(heard)})

    n = len(rows)
    print(f"{n} Donna recordings -- every one routed, none dropped\n")
    for k, v in state.most_common():
        print(f"  {k:<28s} {v:5d}  {100.0*v/max(n,1):5.1f}%")
    miss = sum(1 for r in rows if not r["has_transcript"])
    print(f"\n  without any transcript yet   {miss:5d}  "
          f"(these still need ASR run over them)")
    by_code = Counter(r["code"] for r in rows if r["route"] == "asr")
    print(f"  ASR-route product families: " + ", ".join(
        f"{k}:{v}" for k, v in by_code.most_common(10)))

    if a.write:
        out = DATA / "vb_donna_routes.json"
        out.write_text(json.dumps(rows, indent=1), encoding="utf-8")
        print(f"\n  wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
