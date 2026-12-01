#!/usr/bin/env python3
"""Reorder / filter the review deck so listening time goes where it is scarce.

Donna material is the bottleneck for any Mara prosody claim: 305 recordings
exist but 213 were never matched to a product at all, so her reachable pairs
are a small fraction of Tom's. Reviewing in build order spends the reviewer on
Tom, which is already abundant.

This rewrites cards.json only. Decisions live in a separate file keyed by
digest, so reordering, trimming and restoring the deck never touches work
already done -- a card that was decided stays decided wherever it lands.

    python wb_deck.py --voice donna        # Donna-only deck; ends when done
    python wb_deck.py --front donna        # Donna first, then everything else
    python wb_deck.py --restore            # back to the full build order
"""
import argparse
import json
import shutil
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from paths import REVIEW, DECISIONS            # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

CARDS = REVIEW / "cards.json"
FULL = REVIEW / "cards.full.json"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", default=None,
                    help="keep ONLY this voice; the deck ends when it is done")
    ap.add_argument("--front", default=None,
                    help="put this voice first, keep the rest behind it")
    ap.add_argument("--restore", action="store_true")
    a = ap.parse_args()

    if not CARDS.is_file():
        print(f"missing {CARDS}", file=sys.stderr)
        return 1

    # Keep one pristine copy of the full build so trimming is never lossy.
    if not FULL.is_file():
        shutil.copy2(CARDS, FULL)
        print(f"kept a full copy at {FULL.name}")

    if a.restore:
        shutil.copy2(FULL, CARDS)
        cards = json.loads(CARDS.read_text(encoding="utf-8"))
        print(f"restored full deck: {len(cards)} cards")
        return 0

    cards = json.loads(FULL.read_text(encoding="utf-8"))
    dec = (json.loads(DECISIONS.read_text(encoding="utf-8"))
           if DECISIONS.is_file() else {})

    print(f"full build: {len(cards)} cards")
    print("  by voice: " + ", ".join(
        f"{k}:{v}" for k, v in Counter(
            c.get("speaker", "?") for c in cards).most_common()))

    def undecided(c):
        return c["id"] not in dec

    if a.voice:
        keep = [c for c in cards if c.get("speaker") == a.voice]
        # undecided first, so the deck opens on actual work rather than on
        # cards already answered
        keep.sort(key=lambda c: (not undecided(c),))
        out = keep
        left = sum(1 for c in keep if undecided(c))
        print(f"\nvoice={a.voice}: {len(keep)} cards, {left} still undecided")
        print("  the deck ENDS when they are done -- no drift into other voices")
    elif a.front:
        first = [c for c in cards if c.get("speaker") == a.front]
        rest = [c for c in cards if c.get("speaker") != a.front]
        first.sort(key=lambda c: (not undecided(c),))
        out = first + rest
        left = sum(1 for c in first if undecided(c))
        print(f"\n{a.front} moved to the front: {len(first)} cards, "
              f"{left} undecided, then {len(rest)} others")
    else:
        print("\npick --voice, --front or --restore", file=sys.stderr)
        return 1

    CARDS.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(f"wrote {CARDS}  ({len(out)} cards)")
    print(f"{len(dec)} existing decisions are untouched "
          f"(keyed by digest, not by position)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
