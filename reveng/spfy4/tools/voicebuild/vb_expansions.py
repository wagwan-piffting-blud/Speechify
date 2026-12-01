#!/usr/bin/env python3
"""Every token the front end REWRITES, and what it turns into.

An acronym is a fixed bet. `MPH` always becomes "miles per hour", but she says
"miles an hour" about as often -- so every one of those is two wrong phones
(`p er` where the audio has `eh n`), and the vocabulary audit can never see it
because `mph` is a perfectly ordinary token.

The same trap is set by every abbreviation the FE expands: `KT` -> "keigh tea"
(she may say "knots"), `30S` -> "thirtys" (she may say "thirties"), and
whatever else is in there. Rather than guess which ones matter, DISCOVER them:
align each recording's raw text against the .lab the FE produced from it, and
every place a token changed is an expansion the FE decided on its own.

⚠ The .lab is the FE's realized words -- the thing MFA was aligned against and
therefore the thing the phone labels came from. Where the FE guessed wrong,
the label is wrong no matter how good the alignment was.

    python vb_expansions.py --top 40
"""
import argparse
import json
import os
import re
import sys
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import DATA, REPO  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

OUT = REPO / "reveng" / "en-US" / "donnart" / "output"
AUDIO = OUT / "audio"
ORIG = OUT / "text_orig"
_W = re.compile(r"[A-Za-z0-9'/-]+")


def toks(s):
    return _W.findall(s)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", type=int, default=40)
    ap.add_argument("--min-count", type=int, default=3)
    ap.add_argument("--json", default=str(DATA / "vb_expansions.json"))
    a = ap.parse_args()

    src = ORIG if ORIG.is_dir() else AUDIO
    pairs = Counter()
    where = defaultdict(list)
    n_rec = 0
    for tp in sorted(src.glob("*.txt")):
        if tp.stem.startswith("rvc_"):
            continue
        lp = AUDIO / f"{tp.stem}.lab"
        if not lp.is_file():
            continue
        n_rec += 1
        t = [w.lower() for w in
             toks(tp.read_text(encoding="utf-8", errors="replace"))]
        l = [w.lower() for w in
             toks(lp.read_text(encoding="utf-8", errors="replace"))]
        sm = SequenceMatcher(a=t, b=l, autojunk=False)
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag == "equal":
                continue
            # A rewrite: some run of text tokens became a different run of
            # spoken words. One-to-many is the interesting case (an acronym
            # opening up); keep it bounded so a whole mis-transcribed clause
            # does not masquerade as an expansion.
            if i2 - i1 == 0 or i2 - i1 > 2 or j2 - j1 > 6:
                continue
            src_t = " ".join(t[i1:i2])
            dst_t = " ".join(l[j1:j2])
            if not dst_t or src_t == dst_t:
                continue
            pairs[(src_t, dst_t)] += 1
            if len(where[(src_t, dst_t)]) < 40:
                where[(src_t, dst_t)].append(tp.stem)

    print(f"{n_rec} recordings compared (raw text vs the FE's .lab)\n")
    rows = [(s, d, c) for (s, d), c in pairs.items() if c >= a.min_count]
    rows.sort(key=lambda x: -x[2])
    print(f"  {'text':<16s} {'the FE says':<30s} {'n':>5s}")
    for s, d, c in rows[:a.top]:
        print(f"  {s:<16s} {d:<30s} {c:5d}")

    # Which source tokens have MORE THAN ONE realization? Those are where the
    # FE is context-dependent and a blanket rule would be wrong.
    by_src = defaultdict(list)
    for s, d, c in rows:
        by_src[s].append((d, c))
    multi = {s: v for s, v in by_src.items() if len(v) > 1}
    if multi:
        print(f"\n  tokens with more than one realization "
              f"({len(multi)}) -- context-dependent, do not blanket-rule:")
        for s, v in sorted(multi.items(), key=lambda x: -sum(c for _d, c in x[1]))[:12]:
            alts = ", ".join(f"{d} ({c})" for d, c in sorted(v, key=lambda y: -y[1]))
            print(f"    {s:<14s} {alts}")

    Path(a.json).write_text(json.dumps(
        {"expansions": [{"text": s, "spoken": d, "count": c,
                         "recordings": where[(s, d)]} for s, d, c in rows]},
        indent=1), encoding="utf-8")
    print(f"\nwrote {a.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
