#!/usr/bin/env python3
"""Rebuild the CLI climate narrative from the product's TABLE.

CRS composes these from structured data, so the spoken text IS recoverable --
the numbers come from the authoritative table and only the phrasing has to be
learned, which the transcripts show directly. That is strictly better than
transcribing: verified figures, learned wording, rather than a model guessing
at both.

Read off two transcripts:

    09:09 report  "So far today the low temperature has been 60. The normal
                   low is 50. The record low is 34 degrees which was set in
                   1902."
    16:26 report  "Today's high temperature was 94 degrees. The normal high
                   is 91. The record high is 105 degrees which was set in
                   1934."

so the template branches on time of day -- a morning issuance reports the low
so far, an afternoon one reports the day's high. Every figure traces to a cell:
TODAY MINIMUM/MAXIMUM observed, RECORD + YEAR, NORMAL, the precipitation rows,
and the CLIMATE NORMALS FOR TOMORROW block.

Scored against the transcripts, so the template is checked rather than admired.

    python vb_cli.py --validate
    python vb_cli.py --show 2
"""
import argparse
import os
import re
import sqlite3
import sys
from pathlib import Path

import numpy as np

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
NUM = r"(-?[\d.]+|MM|T)"
MONTHS = ("JANUARY FEBRUARY MARCH APRIL MAY JUNE JULY AUGUST SEPTEMBER "
          "OCTOBER NOVEMBER DECEMBER").split()

RE_SUMMARY = re.compile(r"THE (.+?) CLIMATE SUMMARY FOR ([A-Z]+)\s+(\d+)\s+"
                        r"(\d{4})", re.I)
RE_VALID = re.compile(r"VALID (?:TODAY )?AS OF\s+(\d{1,4})\s*(AM|PM)", re.I)
RE_MINMAX = re.compile(r"^\s*(MAXIMUM|MINIMUM)\s+" + NUM + r"\s+\S+\s*(?:AM|PM)"
                       r"\s+" + NUM + r"\s+(\d{4})\s+" + NUM, re.I | re.M)
RE_PRCP_TODAY = re.compile(r"^\s*TODAY\s+" + NUM + r"\s+" + NUM + r"\s+(\d{4})"
                           r"\s+" + NUM + r"\s+" + NUM, re.I | re.M)
RE_PRCP_MTD = re.compile(r"^\s*MONTH TO DATE\s+" + NUM + r"\s+" + NUM +
                         r"\s+" + NUM, re.I | re.M)
RE_PRCP_YTD = re.compile(r"^\s*SINCE JAN 1\s+" + NUM + r"\s+" + NUM +
                         r"\s+" + NUM, re.I | re.M)
RE_TOM = re.compile(r"^\s*(MAXIMUM|MINIMUM) TEMPERATURE \(F\)\s+" + NUM +
                    r"\s+" + NUM + r"\s+(\d{4})", re.I | re.M)


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def parse_cli(body):
    """Every figure the narrative uses, straight from the table."""
    d = {}
    m = RE_SUMMARY.search(body)
    if m:
        d["site"] = m.group(1).strip()
        d["month"], d["day"], d["year"] = m.group(2), m.group(3), m.group(4)
    m = RE_VALID.search(body)
    if m:
        hhmm, ap = m.group(1), m.group(2).upper()
        hh = int(hhmm) // 100 if len(hhmm) > 2 else int(hhmm)
        d["hour"], d["ampm"] = hh, ap
    for mm in RE_MINMAX.finditer(body):
        key = mm.group(1).lower()
        d[key] = {"obs": mm.group(2), "record": mm.group(3),
                  "record_year": mm.group(4), "normal": mm.group(5)}
    m = RE_PRCP_TODAY.search(body)
    if m:
        d["prcp_today"] = {"obs": m.group(1), "normal": m.group(4),
                           "dep": m.group(5)}
    m = RE_PRCP_MTD.search(body)
    if m:
        d["prcp_mtd"] = {"obs": m.group(1), "normal": m.group(2),
                         "dep": m.group(3)}
    m = RE_PRCP_YTD.search(body)
    if m:
        d["prcp_ytd"] = {"obs": m.group(1), "normal": m.group(2),
                         "dep": m.group(3)}
    for mm in RE_TOM.finditer(body):
        d["tom_" + mm.group(1).lower()] = {
            "normal": mm.group(2), "record": mm.group(3),
            "record_year": mm.group(4)}
    return d


def neg(x):
    """Sub-zero records are SPOKEN "minus 6", not "-6"."""
    s = str(x)
    return f"minus {s[1:]}" if s.startswith("-") else s


def _dep_phrase(dep, unit="inches"):
    v = _f(dep)
    if v is None:
        return None
    if abs(v) < 1e-9:
        return f"which is normal"
    return (f"which is {abs(v):.2f} {unit} "
            f"{'above' if v > 0 else 'below'} normal")


def narrate(d):
    """The narrative CRS speaks, in its own phrasing."""
    if not d.get("site"):
        return ""
    out = []
    mon = d.get("month", "").capitalize()
    when = "this evening" if d.get("ampm") == "PM" else ""
    hh = d.get("hour")
    ap = "p.m." if d.get("ampm") == "PM" else "a.m."
    head = f"The {d['site'].title()} Climate Summary"
    if when:
        head += f" for {when}"
    if hh:
        head += f" as of {hh} {ap}, {mon} {d.get('day','')}, {d.get('year','')}."
    out.append(head)

    # ⚠ The two issuances are different templates, not the same one with a
    # different number. A morning report gives the low SO FAR and closes with
    # tomorrow's normals; an afternoon report gives the day's high AND low and
    # has no tomorrow block at all. Read off the 09:09 and 16:26 transcripts.
    morning = d.get("ampm") == "AM"
    blocks = ["minimum"] if morning else ["maximum", "minimum"]
    for key in blocks:
        t = d.get(key)
        if not t:
            continue
        word = "low" if key == "minimum" else "high"
        if morning:
            out.append(f"So far today the {word} temperature has been "
                       f"{t['obs']}.")
        else:
            out.append(f"Today's {word} temperature was {t['obs']} degrees."
                       if key == "maximum" else
                       f"Today's {word} temperature was {t['obs']}.")
        out.append(f"The normal {word} is {t['normal']}.")
        out.append(f"The record {word} is {neg(t['record'])} degrees which was "
                   f"set in {t['record_year']}.")

    pt, pm_, py = (d.get("prcp_today"), d.get("prcp_mtd"), d.get("prcp_ytd"))
    if pt and pm_:
        # Morning says "has fallen" (the day is still running); afternoon says
        # "fell today".
        verb = "has fallen" if morning else "fell today"
        if _f(pt["obs"]) == 0.0:
            out.append(f"No precipitation {verb}, which leaves the "
                       f"monthly total at {pm_['obs']} inches.")
        else:
            out.append(f"{pt['obs']} inches of precipitation {verb}, "
                       f"which leaves the monthly total at {pm_['obs']} "
                       f"inches.")
        dv = _f(pm_["dep"])
        if dv is not None and abs(dv) > 1e-9:
            out.append(f"This is {abs(dv):.2f} inches "
                       f"{'above' if dv > 0 else 'below'} the normal amount of "
                       f"{pm_['normal']} inches for {mon}.")
    if py:
        ph = _dep_phrase(py["dep"])
        out.append(f"The total precipitation for the year still stands at "
                   f"{py['obs']} inches, {ph}."
                   if ph else
                   f"The total precipitation for the year still stands at "
                   f"{py['obs']} inches.")
    tmax, tmin = d.get("tom_maximum"), d.get("tom_minimum")
    if morning and tmax and tmin:
        out.append(f"The normal high temperature for tomorrow is "
                   f"{tmax['normal']} degrees, and the normal low is "
                   f"{tmin['normal']}.")
        out.append(f"The record high for tomorrow is {neg(tmax['record'])} "
                   f"which occurred in {tmax['record_year']}, and the record "
                   f"low is {neg(tmin['record'])}, which occurred in "
                   f"{tmin['record_year']}.")
    return " ".join(out)


def pairs(code="CLI"):
    con = sqlite3.connect(f"file:{DATA/'wayback.sqlite'}?mode=ro", uri=True)
    pid_of = {}
    for office, stem, timestamp, pid in con.execute(
            "SELECT office, stem, timestamp, product_id FROM texts"):
        if pid:
            pid_of[((office or "").lower(), str(timestamp), stem)] = pid
    con.close()
    iem = SM.iem_index()
    out = []
    for p in sorted((Path(BY_SPEAKER) / "donna").glob("*.mp3")):
        m = NAME.match(p.name)
        if not m or code.upper() not in m.group(3).upper():
            continue
        office, timestamp, stem = m.group(1).lower(), m.group(2), m.group(3)
        pid = pid_of.get((office, timestamp, stem))
        body = iem.get(pid) if pid else None
        heard = SM.whisper_text(office, timestamp, stem)
        if body and heard:
            out.append((office, stem, body, heard))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--validate", action="store_true")
    ap.add_argument("--show", type=int, default=0)
    a = ap.parse_args()

    ps = pairs("CLI")
    print(f"{len(ps)} CLI recordings with product text and a transcript")
    if not ps:
        return 1
    if a.show:
        for office, stem, body, heard in ps[:a.show]:
            d = parse_cli(body)
            print(f"\n=== {office}/{stem}   parsed keys: {sorted(d)}")
            print(f"  BUILT  {narrate(d)}")
            print(f"  HEARD  {heard}")
        return 0
    if a.validate:
        raw, built = [], []
        for _o, _s, body, heard in ps:
            d = parse_cli(body)
            n = narrate(d)
            ht = SM.toks(heard)
            raw.append(SM.order_ratio(SM.toks(body), ht))
            built.append(SM.order_ratio(SM.toks(n), ht) if n else 0.0)
        r, b = np.array(raw), np.array(built)
        print(f"\n  {'text':<22s} {'median':>8s} {'mean':>8s} {'p10':>8s}")
        print(f"  {'raw product':<22s} {np.median(r):8.3f} {r.mean():8.3f} "
              f"{np.percentile(r,10):8.3f}")
        print(f"  {'rebuilt narrative':<22s} {np.median(b):8.3f} "
              f"{b.mean():8.3f} {np.percentile(b,10):8.3f}")
        print(f"\n  {int(np.sum(b > r))}/{len(b)} improved by rebuilding")
    return 0


if __name__ == "__main__":
    sys.exit(main())
