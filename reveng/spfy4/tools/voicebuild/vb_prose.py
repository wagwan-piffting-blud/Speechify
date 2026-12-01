#!/usr/bin/env python3
"""Turn raw product markup into the PROSE the CRS box actually speaks.

Donna says zero "dot"/"dash"/"slash" in 21,923 words; our renders say 1.29 per
100 because we fed the engine raw product text. CRS formats first -- the VIP
layer -- and that prose is what her audio contains, so it is what the front end
must be given and what any ASR measurement must be made against.

Every rule here is checkable rather than stylistic: the 78 recordings that have
BOTH a product text and a transcript say what the box did with the markup, so
each rule is scored by whether it moves the normalised text closer to what she
was heard to say.

    python vb_prose.py --validate
    python vb_prose.py --show 2
"""
import argparse
import json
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

# Compass points. Longest first so NNE is not eaten by N.
COMPASS = [
    ("NNE", "north northeast"), ("ENE", "east northeast"),
    ("ESE", "east southeast"), ("SSE", "south southeast"),
    ("SSW", "south southwest"), ("WSW", "west southwest"),
    ("WNW", "west northwest"), ("NNW", "north northwest"),
    ("NE", "northeast"), ("NW", "northwest"),
    ("SE", "southeast"), ("SW", "southwest"),
    ("N", "north"), ("S", "south"), ("E", "east"), ("W", "west"),
]
# Units and abbreviations. The engine spells anything it does not know
# letter by letter, which is exactly what must not happen in prose.
ACRONYM = [
    ("MPH", "miles per hour"), ("KTS", "knots"), ("KT", "knots"),
    ("NM", "nautical miles"), ("FT", "feet"), ("IN", "inches"),
    ("NWS", "National Weather Service"),
    ("EDT", "Eastern Daylight Time"), ("EST", "Eastern Standard Time"),
    ("CDT", "Central Daylight Time"), ("CST", "Central Standard Time"),
    ("MDT", "Mountain Daylight Time"), ("MST", "Mountain Standard Time"),
    ("PDT", "Pacific Daylight Time"), ("PST", "Pacific Standard Time"),
    ("AM", "A M"), ("PM", "P M"),
    ("TSTMS", "thunderstorms"), ("TSTM", "thunderstorm"),
    ("SHWRS", "showers"), ("SHWR", "shower"),
    ("VSBY", "visibility"), ("TEMPS", "temperatures"),
    ("HWO", "Hazardous Weather Outlook"),
]


def _compass(m):
    return dict(COMPASS)[m.group(1).upper()]


# Bulletins write clock times as four digits: "0400 PM", "426 PM". Spoken, that
# is "4 PM" and "4 26 PM" -- she says "4 p.m.", not "zero four hundred".
_TIME4_RE = re.compile(r"\b(\d{1,2})(\d{2})\s+(AM|PM)\b", re.I)


def _time4(m):
    hh, mm, ap = int(m.group(1)), m.group(2), m.group(3).upper()
    return f"{hh} {ap}" if mm == "00" else f"{hh} {int(mm)} {ap}"


_COMPASS_RE = re.compile(
    r"\b(" + "|".join(c for c, _x in COMPASS) + r")\b(?=\s+(?:WINDS?|WIND|"
    r"AT|AROUND|BECOMING|SHIFTING|TO)\b)", re.I)
_ACRO_RE = [(re.compile(r"\b" + a + r"\b", re.I), b) for a, b in ACRONYM]
_PERIOD_RE = re.compile(r"^\.([A-Z][A-Z0-9 .'/-]*?)\.\.\.", re.M)
_ZONE_RE = re.compile(r"^([A-Z0-9][A-Z0-9 ./'>()-]*?)-\s*$", re.M)


# The transmission header. None of it is spoken -- she opens on the narrative
# ("The Amarillo Climate Summary..."), not on "000 CDUS44 KAMA 041409 CLIAMA".
# Leaving it in feeds a block of unspoken text into every comparison and, worse,
# into the labels of whatever units get cut from the start of the audio.
_HDR = [
    re.compile(r"^\d{3}\s*$"),                        # leading 000
    re.compile(r"^[A-Z]{4}\d{2}\s+[A-Z]{4}\s+\d{6}"),  # WMO id
    re.compile(r"^[A-Z]{3}[A-Z0-9]{2,3}\s*$"),         # AFOS PIL
    re.compile(r"^\s*\d{3,4}\s+(AM|PM)\s+[A-Z]{2,4}\s+"),  # issuance time
    re.compile(r"^NATIONAL WEATHER SERVICE\b"),
    re.compile(r"^[.\s-]*$"),                          # rules of dots/dashes
    re.compile(r"^\s*&&\s*$"),
    re.compile(r"^\s*\$\$\s*$"),
]


# A rule line of dots or dashes closes the transmission header in the products
# that have one; she opens on the narrative directly after it.
_RULE = re.compile(r"^\s*[.\-_=]{10,}\s*$")


def strip_header(text):
    lines = (text or "").split("\n")
    # If a rule line exists near the top, everything above it is header --
    # including title and office lines that no pattern would catch.
    for i, line in enumerate(lines[:25]):
        if _RULE.match(line):
            lines = lines[i + 1:]
            break
    out, started = [], False
    for line in lines:
        if not started:
            # ⚠ Do NOT stop at the first non-matching line. The header block is
            # interleaved ("CLIMATE REPORT" between the PIL and the office
            # line), so stopping there left three unspoken lines in the text.
            if (any(rx.match(line) for rx in _HDR) or not line.strip()
                    or _RULE.match(line)):
                continue
            if line.strip().startswith("..."):
                started = True
            elif re.match(r"^[A-Z0-9 ,./'()-]{1,60}$", line.strip()):
                continue          # short all-caps title/office line
            else:
                started = True
        out.append(line)
    return "\n".join(out)


def to_prose(text, expand_acronyms=True, drop_header=True):
    """Raw product markup -> the prose CRS speaks."""
    if not text:
        return ""
    t = strip_header(text) if drop_header else text
    # ".TODAY...SUNNY" -> "Today. Sunny"   (the marker is formatting, not a word)
    t = _PERIOD_RE.sub(lambda m: m.group(1).capitalize() + ". ", t)
    # Zone header lines end in '-'; the name IS spoken, the dash is not.
    t = _ZONE_RE.sub(lambda m: m.group(1) + ". ", t)
    t = t.replace("...", ". ").replace("..", ". ")
    t = re.sub(r"(?<=[A-Za-z])-(?=[A-Za-z])", " ", t)   # hyphen is not "dash"
    t = t.replace("-", " ").replace("/", " ")
    if expand_acronyms:
        t = _TIME4_RE.sub(_time4, t)
        t = _COMPASS_RE.sub(_compass, t)
        for rx, rep in _ACRO_RE:
            t = rx.sub(rep, t)
    t = re.sub(r"\s+", " ", t)
    t = re.sub(r"\s+([.,])", r"\1", t)
    t = re.sub(r"\.\s*\.", ".", t)
    return t.strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--validate", action="store_true")
    ap.add_argument("--show", type=int, default=0)
    a = ap.parse_args()

    con = sqlite3.connect(f"file:{DATA/'wayback.sqlite'}?mode=ro", uri=True)
    pid_of = {}
    for office, stem, timestamp, pid in con.execute(
            "SELECT office, stem, timestamp, product_id FROM texts"):
        if pid:
            pid_of[((office or "").lower(), str(timestamp), stem)] = pid
    con.close()
    iem = SM.iem_index()

    pairs = []
    for p in sorted((Path(BY_SPEAKER) / "donna").glob("*.mp3")):
        m = NAME.match(p.name)
        if not m:
            continue
        office, timestamp, stem = m.group(1).lower(), m.group(2), m.group(3)
        pid = pid_of.get((office, timestamp, stem))
        body = iem.get(pid) if pid else None
        heard = SM.whisper_text(office, timestamp, stem)
        if body and heard:
            pairs.append((office, stem, body, heard))
    print(f"{len(pairs)} recordings with BOTH product text and a transcript")
    if not pairs:
        return 1

    if a.show:
        for office, stem, body, heard in pairs[:a.show]:
            cands = SM.candidates(body, "section")
            pick = SM.choose(heard, cands, None, "order")
            raw = pick[1] if pick else body
            print(f"\n=== {office}/{stem}")
            print(f"  RAW    {raw[:200]}")
            print(f"  PROSE  {to_prose(raw)[:200]}")
            print(f"  HEARD  {heard[:200]}")
        return 0

    if a.validate:
        # Each variant scored the same way: order-ratio of the normalised
        # section against what she was heard to say.
        variants = {
            "raw markup": lambda s: s,
            "prose, keep header": lambda s: to_prose(s, True, False),
            "prose, no acronyms": lambda s: to_prose(s, False, True),
            "prose + acronyms": lambda s: to_prose(s, True, True),
        }
        print()
        for label, fn in variants.items():
            sc = []
            for _o, _s, body, heard in pairs:
                cands = SM.candidates(body, "section")
                pick = SM.choose(heard, cands, None, "order")
                if not pick:
                    continue
                sc.append(SM.order_ratio(SM.toks(fn(pick[1])),
                                         SM.toks(heard)))
            if sc:
                v = np.array(sc)
                print(f"  {label:<22s} match to what she said: "
                      f"median {np.median(v):.3f}  mean {v.mean():.3f}  "
                      f"p10 {np.percentile(v,10):.3f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
