#!/usr/bin/env python3
"""Flag corpus lines that are not speech, without re-rendering anything.

The envelope stripper leaves forecast TABLES behind when they carry enough
letters to pass a character-ratio test. One survivor from the probe set:

    temperature precipitation gran quivira thirty eight sixty five thirty
    five sixty two zero zero zero zero upper tularosa valley tonight

That renders as a run of isolated numbers with no sentence prosody. Units cut
from it would carry list intonation into ordinary words, and it is the kind of
material a voice build should never see.

Re-cutting the corpus would invalidate the ids everything already uses, so
this marks instead: a sidecar of ids to exclude, which the build reads and the
renders survive.

    python vb_audit.py
"""
import argparse
import json
import os
import re
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))

from paths import DATA  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

CORPUS = DATA / "vb_corpus.json"
OUT = DATA / "vb_exclude.json"

_NUM = re.compile(r"^[-+]?\d[\d,./]*$")
_SLASH = re.compile(r"\s/\s|\d\s+\d\s+\d")


def verdict(text):
    """None if the line is usable, else the reason it is not.

    ⚠ The first version of this flagged 23.7% of the corpus and most of it was
    good material. "West winds 10 to 15 mph." is not number-heavy junk, it is
    the single most characteristic sentence in a weather broadcast, and
    ".FRIDAY NIGHT...Mostly clear." is a complete spoken utterance rather than
    a fragment. Both were being thrown away by thresholds that measured
    surface statistics instead of the thing they claimed to detect.

    What is actually unusable is a TABLE: a run of bare numbers with no
    sentence around them. That is what these two rules test, and nothing else.
    """
    toks = text.split()
    nums = sum(1 for t in toks if _NUM.match(t))
    if nums >= 4:
        return "number-run"
    if _SLASH.search(text):
        return "table-columns"
    # Count LETTER RUNS, not `isalpha()` tokens: ".FRIDAY NIGHT...Mostly
    # clear." is four words, and testing the raw tokens said it was zero.
    if len(re.findall(r"[A-Za-z]{2,}", text)) < 2:
        return "too-few-words"
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--show", type=int, default=5)
    a = ap.parse_args()

    rows = json.loads(CORPUS.read_text(encoding="utf-8"))["rows"]
    bad, kinds, samples = [], Counter(), {}
    for r in rows:
        if r["source"] != "existing":
            continue
        why = verdict(r["text"])
        if why:
            bad.append(r["id"])
            kinds[why] += 1
            samples.setdefault(why, []).append(r["text"])

    n_ex = sum(1 for r in rows if r["source"] == "existing")
    print(f"{n_ex:,} product-prose lines, {len(bad):,} flagged "
          f"({100.0*len(bad)/max(n_ex,1):.1f}%)")
    for why, c in kinds.most_common():
        print(f"\n  {why}  {c:,}")
        for s in samples[why][:a.show]:
            print(f"    {s[:100]}")

    OUT.write_text(json.dumps({"exclude": bad, "reasons": dict(kinds)},
                              indent=1), encoding="utf-8")
    print(f"\nwrote {OUT}  ({len(bad):,} ids)")
    print("  renders are KEPT; the build reads this list and skips them")
    return 0


if __name__ == "__main__":
    sys.exit(main())
