"""OOV rate of the aligner's .lab tokens against the dictionary it will use.

⛔ Read each .lab SEPARATELY. Concatenating them and splitting on whitespace
glues the last word of a file without a trailing newline to the first word of
the next, which manufactures thousands of fake compounds ("abouta",
"ablationthese") and reads as a catastrophic OOV rate that does not exist.

The number that matters is the TOKEN rate, not the type rate: one rare proper
noun aligning to `spn` costs one span, while a common function word missing
would poison thousands. Both are reported, split by corpus arm, because the new
batch and the carried-over base can fail independently and the fix differs.
"""
import argparse
import collections
import os
import sys
from pathlib import Path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True)
    ap.add_argument("--dict", required=True)
    ap.add_argument("--new-prefix", default="st2_px",
                    help="labs with this prefix are the new batch")
    ap.add_argument("--show", type=int, default=25)
    a = ap.parse_args()

    words = set()
    for ln in open(a.dict, encoding="utf-8", errors="replace"):
        w = ln.split("\t")[0].strip()
        if w:
            words.add(w)
    print(f"{len(words):,} dictionary headwords")

    arms = {"new": collections.Counter(), "base": collections.Counter()}
    tot = {"new": 0, "base": 0}
    nfiles = {"new": 0, "base": 0}
    noeol = 0
    for p in Path(a.dir).rglob("*.lab"):
        raw = p.read_text(encoding="utf-8", errors="replace")
        if raw and not raw.endswith("\n"):
            noeol += 1
        arm = "new" if p.name.startswith(a.new_prefix) else "base"
        nfiles[arm] += 1
        for t in raw.split():
            tot[arm] += 1
            if t not in words:
                arms[arm][t] += 1

    print(f"{noeol:,} .lab files have no trailing newline "
          f"(harmless per-file, fatal if they are ever cat'd together)\n")
    for arm in ("new", "base"):
        n = tot[arm]
        if not n:
            continue
        bad = sum(arms[arm].values())
        print(f"{arm:<5} {nfiles[arm]:>6,} files  {n:>9,} tokens  "
              f"{len(arms[arm]):>6,} OOV types  {bad:>7,} OOV tokens  "
              f"= {100.0 * bad / n:.2f}%")
    print()
    for arm in ("new", "base"):
        if not arms[arm]:
            continue
        print(f"most frequent OOV in {arm}:")
        for w, c in arms[arm].most_common(a.show):
            print(f"   {c:>6,}  {w}")
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
