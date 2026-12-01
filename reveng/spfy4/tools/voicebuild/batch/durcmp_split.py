"""align_durcmp, split by provenance.

Her 304 recordings are byte-identical between the two alignments, so they are
the CONTROL inside this comparison: whatever they show is the tool's own noise
plus the phrase-final repair, not the audio swap. Only the `st2_*` stems
actually changed, and 77% of the paired phones come from her, which is enough
to bury the effect in an aggregate.
"""
import os
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = r"/home/wags/Documents/Speechify/reveng/spfy4/tools/voicebuild"
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)
from vb_slotsrc import tg_tiers  # noqa: E402
from vb_stemclass import stem_is_synth  # noqa: E402

A = Path(sys.argv[1])
B = Path(sys.argv[2])
SKIP = {"", "sil", "sp", "spn"}


def load(p):
    t = tg_tiers(p)
    if not t:
        return None
    return [(a, b, s.strip()) for a, b, s in t.get("phones", [])
            if s.strip() and s.strip() not in SKIP]


groups = {"HER (control, same audio)": [], "SYNTH (swapped)": []}
mismatch = {k: 0 for k in groups}
files = {k: 0 for k in groups}
for f in sorted(os.listdir(A)):
    if not f.endswith(".TextGrid") or not (B / f).is_file():
        continue
    key = ("SYNTH (swapped)" if stem_is_synth(os.path.splitext(f)[0])
           else "HER (control, same audio)")
    pa, pb = load(A / f), load(B / f)
    if pa is None or pb is None:
        continue
    files[key] += 1
    if len(pa) != len(pb):
        mismatch[key] += 1
        continue
    for (a0, a1, s), (b0, b1, t) in zip(pa, pb):
        if s == t:
            groups[key].append((s, (a1 - a0) * 1000.0, (b1 - b0) * 1000.0))

for key, rows in groups.items():
    if not rows:
        continue
    ta = sum(r[1] for r in rows)
    tb = sum(r[2] for r in rows)
    n = len(rows)
    print(f"\n{key}")
    print(f"  files {files[key]}   phone-count mismatch {mismatch[key]}"
          f"   paired phones {n:,}")
    print(f"  total speech  A {ta / 1000:8.1f}s   B {tb / 1000:8.1f}s"
          f"   ratio {tb / max(ta, 1e-9):.4f}")
    print(f"  mean phone    A {ta / n:8.1f}ms  B {tb / n:8.1f}ms")
    big = [r for r in rows if r[1] > 20 and r[2] < 0.6 * r[1]]
    grew = [r for r in rows if r[1] > 20 and r[2] > 1.6 * r[1]]
    print(f"  shortened >40% (span >20ms): {len(big):,}"
          f"   lengthened >60%: {len(grew):,}")
