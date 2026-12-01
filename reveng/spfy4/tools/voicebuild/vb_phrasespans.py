#!/usr/bin/env python3
r"""Emit --compress keep spans for named PHRASES, straight from the TextGrids.

⭐ WHY NOT vb_keepspans --keep-phrases. That flag matches over a built voice's
`_WORD_` anchors, and `--rvc-policy prefer-real` deletes a synthetic anchor for
any token the real recordings can already say (vb_chunk.c:1012). That rule is
correct for single words -- her own "hail" should beat a rendered one -- but it
strips the COMMON words out of a synthetic recording's anchor stream, so a
multi-word run can never be consecutive and the phrase matches nothing. Measured
on crstom_wx: "Pea size hail is expected with this storm." kept ZERO anchors,
and "Residents can expect pea size hail across the warned area." kept three,
`expect size warned`.

A phrase span is just first-word-start to last-word-end in one recording, which
is exactly what the aligner already wrote. Reading it here needs no rebuild, no
change to selection policy, and cannot be defeated by an anchor filter.

⚠ Emits spans only. Union it with the ordinary vb_keepspans output; both are
`stem<TAB>lo_ms<TAB>hi_ms` in recording-relative milliseconds, so a plain
concatenation plus the builder's own merge is all that is needed.

⚠ The pad and lead must match the keep list this is unioned with, or the
phrase spans get a different trailing margin from everything else and WSOLA
reads past the last sample of exactly those units.

    py vb_phrasespans.py --tg-dir /home/wags/ctmp/px2elM_tom_wx_tg \
        --phrases /home/wags/ctmp/sweep/keep_phrases.txt --max-per-phrase 6 \
        --out /home/wags/ctmp/sweep/phrase_spans_tom.tsv

SPDX-License-Identifier: GPL-3.0-or-later
"""
import argparse
import os
import re
import sys
from collections import Counter
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from vb_aligndrift import tg_words                        # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

PUNCT = re.compile(r"[^a-z0-9']+")


def norm(w):
    return PUNCT.sub("", w.lower())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tg-dir", required=True)
    ap.add_argument("--phrases", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--max-per-phrase", type=int, default=6)
    ap.add_argument("--lead-ms", type=int, default=5,
                    help="must match the keep list this is unioned with")
    ap.add_argument("--pad-ms", type=int, default=20,
                    help="⚠ WSOLA reads past a unit's last sample; 8 was "
                         "measured to be too little")
    ap.add_argument("--prefer", default="",
                    help="comma-separated stem prefixes to take FIRST, so a "
                         "real recording wins over a rendered one where both "
                         "have the phrase")
    a = ap.parse_args()

    phrases = []
    for ln in Path(a.phrases).read_text(encoding="utf-8").splitlines():
        s = ln.strip()
        if s and not s.startswith("#"):
            phrases.append([norm(w) for w in s.split() if norm(w)])
    phrases = [p for p in phrases if p]
    print(f"  {len(phrases)} phrase(s)")

    tgs = sorted(Path(a.tg_dir).glob("*.TextGrid"))
    print(f"  {len(tgs):,} TextGrid(s) in {a.tg_dir}")
    pref = [s.strip() for s in a.prefer.split(",") if s.strip()]

    def rank(p):
        for i, q in enumerate(pref):
            if p.stem.startswith(q):
                return i
        return len(pref)

    tgs.sort(key=lambda p: (rank(p), p.stem))

    hits = Counter()
    rows = []
    for p in tgs:
        try:
            words = tg_words(p)
        except Exception:
            continue
        if not words:
            continue
        toks = [norm(w[0]) for w in words]
        for ph in phrases:
            key = " ".join(ph)
            if hits[key] >= a.max_per_phrase:
                continue
            k = len(ph)
            for i in range(len(toks) - k + 1):
                if toks[i:i + k] != ph:
                    continue
                if hits[key] >= a.max_per_phrase:
                    break
                lo = max(0, int(words[i][1] * 1000) - a.lead_ms)
                hi = int(words[i + k - 1][2] * 1000) + a.pad_ms
                if hi <= lo:
                    continue
                rows.append((p.stem, lo, hi))
                hits[key] += 1

    got = [" ".join(p) for p in phrases if hits[" ".join(p)]]
    missing = [" ".join(p) for p in phrases if not hits[" ".join(p)]]
    print(f"  {len(rows):,} span(s) over {len(got)} phrase(s), "
          f"{sum(hits.values())} run(s)")
    if missing:
        print(f"  ⚠ NOT FOUND in any TextGrid ({len(missing)}): "
              + "; ".join(missing[:12]) + (" ..." if len(missing) > 12 else ""))
    Path(a.out).write_text(
        "\n".join(f"{s}\t{lo}\t{hi}" for s, lo, hi in rows) + "\n",
        encoding="utf-8")
    print(f"  wrote {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
