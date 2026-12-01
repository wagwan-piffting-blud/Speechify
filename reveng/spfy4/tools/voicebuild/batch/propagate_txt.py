#!/usr/bin/env python3
"""Push donnart's corrected .txt into donnast2, the corpus the build reads.

vb_textedit.py edits `donnart/output/audio`. `donnast2` is the assembled
corpus -- her 304 recordings plus 1,044 StyleTTS2 renders -- and its copies of
her text are byte-identical to donnart's by construction. They were NOT
updated, so the junk the rules just removed is still sitting in the build's
input.

⚠ Only files that already exist on both sides and differ are touched, and
every difference is reported. A silent copy over a file that had diverged for
some other reason would be a way to lose work.
"""
import filecmp
import os
import shutil
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
SRC = Path(r"/home/wags/Documents/Speechify/reveng/en-US/donnart"
           r"/output/audio")
DST = Path(r"/home/wags/Documents/Speechify/reveng/en-US/donnast2"
           r"/output/audio")
apply = "--apply" in sys.argv

same = diff = missing = 0
changed = []
for p in sorted(SRC.glob("*.txt")):
    q = DST / p.name
    if not q.is_file():
        missing += 1
        continue
    if filecmp.cmp(p, q, shallow=False):
        same += 1
        continue
    diff += 1
    changed.append(p.name)
    if apply:
        shutil.copy2(p, q)

print(f"{same + diff + missing} donnart .txt: {same} identical, "
      f"{diff} differ, {missing} absent from donnast2")
for n in changed[:20]:
    print(f"    {n}")
if len(changed) > 20:
    print(f"    ... and {len(changed)-20} more")
print("COPIED" if apply else "dry run -- re-run with --apply")
