#!/usr/bin/env python3
"""The NATURAL CONTINUATION pairs: how a run leaves at a phone boundary.

Diagnosed on "per": the DP had two paths costing exactly 1000 and the F0-edge
curve broke the tie toward a MID-VOWEL splice. Hand-adding two boundary pairs
flipped it to the native word with the seam at the er|aw boundary -- the arm
the user confirmed clean. This generalises that.

`vb_hash_cost` keeps KBEST lefts per RIGHT unit by spectral distance, so a
SECOND-half unit can end up with zero cheap ways out; continuing natively then
costs 1000 while a foreign mid-phone splice costs ~1, and the mid-vowel cut
wins. The pairs that fix it are not the spectrally closest, they are the
CONTEXTUALLY right ones:

    u  is a SECOND half of phone P, and in its own recording phone Q follows
    w  is a FIRST half of phone Q whose own left context is P

    -> (u, w) is a phone-boundary join that continues u's run into a Q that
       expects to be preceded by a P.

Both facts are already in `<voice>.keys`, the per-unit prsl triphone
(left*10000 + centre*100 + right, hp = feat*2 + side), so this needs no audio
and no scoring pass.

⚠ COST IS A CONSTANT HERE, AND THAT IS DEFENSIBLE. `vb_hash_cost.c` is
explicit that "MEMBERSHIP dominates the exact value" -- tom's stored costs run
0.64-3.12 against a 1000 miss. These pairs exist to be PRESENT.

⚠ PAIR WITH A BLACKLIST OR IT DOES NOTHING ON ITS OWN. A cheap boundary join
only wins if the mid-phone alternative is dearer; see vb_hashprice
--blacklist-midphone, and the Ghidra caveat there.

    py vb_hashcont.py --voice crsmara2 --per-unit 4 --out cont.bin
"""
import argparse
import os
import struct
import sys
from collections import defaultdict

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

import vb_vin as V     # noqa: E402
import vb_listen as L  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", default="crsmara2")
    ap.add_argument("--per-unit", type=int, default=4,
                    help="continuation partners per second-half unit")
    ap.add_argument("--cost", type=float, default=1.0)
    ap.add_argument("--seed", type=int, default=1337)
    ap.add_argument("--merge", default=None)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    d = L.VOICES[a.voice]
    riff = V.Riff(V.read_encoded(d / f"{a.voice}.vin"))
    ver, ud = V.unit_version(riff)
    n_units = len(ud) // V.UNIT_LAYOUT[ver]["size"]
    keys = np.fromfile(d / f"{a.voice}.keys", dtype="<u4", count=n_units)
    if keys.size != n_units:
        print("keys file short", file=sys.stderr)
        return 1
    left = (keys // 10000) % 100
    centre = (keys // 100) % 100
    right = keys % 100
    second = (centre % 2) == 1          # a SECOND half can be left of a join
    first = (centre % 2) == 0           # a FIRST half can be right of a join
    print(f"{a.voice}: {n_units:,} units, "
          f"{int(second.sum()):,} second halves, {int(first.sum()):,} first")

    # Index first-half units by (their centre hp, their left-context hp).
    idx = defaultdict(list)
    fi = np.nonzero(first)[0]
    for u in fi.tolist():
        idx[(int(centre[u]), int(left[u]))].append(u)
    print(f"  {len(idx):,} distinct (centre, left-context) classes")

    rnd = np.random.default_rng(a.seed)
    out_l, out_r = [], []
    si = np.nonzero(second)[0]
    hit = 0
    for u in si.tolist():
        # u's own next phone is `right[u]`; a FIRST half of it is 'right & ~1'
        # ⚠ CONTEXT HP CODES CARRY THE SAME SIDE AS THE UNIT. 92059 is er.1
        # (centre 31) and its RIGHT context is stored as aw.1 (09), not aw.0;
        # meanwhile 93006 is aw.0 (centre 08) and its LEFT context is er.0
        # (30), not er.1. Matching them verbatim finds nothing -- it returned
        # 0 of 140,295 -- so normalise both to the first-half code.
        want_centre = int(right[u]) & ~1
        cands = idx.get((want_centre, int(centre[u]) & ~1))
        if not cands:
            continue
        hit += 1
        if len(cands) > a.per_unit:
            pick = rnd.choice(len(cands), size=a.per_unit, replace=False)
            sel = [cands[i] for i in pick.tolist()]
        else:
            sel = cands
        for w in sel:
            out_l.append(u)
            out_r.append(w)
    print(f"  {hit:,} of {si.size:,} second halves had a continuation class "
          f"({100.0 * hit / max(si.size, 1):.1f}%)")
    print(f"  {len(out_l):,} continuation pairs "
          f"({len(out_l) / max(n_units, 1):.1f} per unit)")

    pairs = {}
    if a.merge:
        with open(a.merge, "rb") as f:
            n_u, n_p = struct.unpack("<II", f.read(8))
            raw = np.frombuffer(f.read(n_p * 12),
                                dtype=np.uint8).reshape(n_p, 12)
        ml = raw[:, 0:4].copy().view("<u4").ravel()
        mr = raw[:, 4:8].copy().view("<u4").ravel()
        mc = raw[:, 8:12].copy().view("<f4").ravel()
        for x, y, z in zip(ml.tolist(), mr.tolist(), mc.tolist()):
            pairs[(x, y)] = z
        print(f"  merging {n_p:,} from {os.path.basename(a.merge)}")
    added = 0
    for x, y in zip(out_l, out_r):
        if (x, y) not in pairs:
            pairs[(x, y)] = a.cost
            added += 1
    allp = sorted(pairs)
    n = len(allp)
    with open(a.out, "wb") as f:
        f.write(struct.pack("<II", n_units, n))
        arr = np.zeros((n, 12), dtype=np.uint8)
        La = np.array([p[0] for p in allp], dtype="<u4")
        Ra = np.array([p[1] for p in allp], dtype="<u4")
        Ca = np.array([pairs[p] for p in allp], dtype="<f4")
        arr[:, 0:4] = La.view(np.uint8).reshape(n, 4)
        arr[:, 4:8] = Ra.view(np.uint8).reshape(n, 4)
        arr[:, 8:12] = Ca.view(np.uint8).reshape(n, 4)
        f.write(arr.tobytes())
    print(f"-> {a.out}  ({n:,} pairs, {added:,} new, "
          f"{n / max(n_units, 1):.1f} per unit)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
