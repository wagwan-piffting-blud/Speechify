#!/usr/bin/env python3
"""Assemble a DOMAIN pick sample from her own product text.

The Brown sample is general English and it is what the voice has to survive on
for arbitrary input -- but it never writes "emergency vehicles may not be able
to reach you" or "thirty point one nine", so the units those phrases need were
cut to the floor and the words came out as "norm" and "five". 39 of 40 differing
hops on that phrase chose differently because the baseline's unit was simply not
in the compressed inventory.

Her recordings' own `.txt` IS the domain: raw CRS product text, the same layer
the demos feed the FE. Using it to decide what to KEEP is demand estimation for
the target application, not circularity -- the circularity rule applies to
measuring quality, not to choosing what to retain.

⚠ REAL RECORDINGS ONLY. An `st2_*` .txt is a Brown line already in the other
sample, so including it would just double-count general prose.
"""
import re
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, r"/home/wags/Documents/Speechify/reveng/spfy4"
                   r"/tools/voicebuild")
from vb_stemclass import stem_is_synth  # noqa: E402

CORPUS = Path(r"/home/wags/Documents/Speechify/reveng/en-US/donnast2"
              r"/output/audio")


def main():
    out = Path(sys.argv[1])
    rows, skipped = [], 0
    for p in sorted(CORPUS.glob("*.txt")):
        if stem_is_synth(p.stem):
            continue
        t = p.read_text(encoding="utf-8", errors="replace")
        t = re.sub(r"\s+", " ", t).strip()
        if len(t) < 40:
            skipped += 1
            continue
        rows.append(f"{p.stem}|{t}")
    out.write_text("\n".join(rows) + "\n", encoding="utf-8")
    words = sum(len(r.split("|", 1)[1].split()) for r in rows)
    print(f"  {len(rows):,} real product texts ({skipped} too short), "
          f"{words:,} words -> {out}")


if __name__ == "__main__":
    main()
