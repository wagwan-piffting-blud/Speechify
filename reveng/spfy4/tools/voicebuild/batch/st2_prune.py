#!/usr/bin/env python3
"""Rank every StyleTTS2 recording by what it actually CONTRIBUTES.

39.3% of our slot requests land in a pool of 5 candidates or fewer, against
jill's 6.5% -- and we ship 490,572 units against her 185,475. So the inventory
is not small, it is piled in the wrong places: a few enormous pools on common
contexts and a starved tail everywhere else. "We say few things many times."

A recording earns its place by putting units into contexts that NEED them. This
scores each one by

    value = sum over its units of  1 / (1 + pool size of that unit's context)

so a unit landing in a pool of 2 is worth ~0.33 and one landing in a pool of
200 is worth ~0.005. Recordings at the bottom are adding copies of what we
already have twenty of.

⚠ REAL RECORDINGS ARE NEVER SCORED FOR REMOVAL. Her own audio is the thing the
synthetic material exists to support, and `--rvc-policy prefer-real` already
makes it win. Only `st2_`/`rvc_` stems appear here.
"""
import os
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

sys.path.insert(0, r"/home/wags/Documents/Speechify/reveng/spfy4/tools")
sys.path.insert(0, r"/home/wags/Documents/Speechify/reveng/spfy4/tools/wayback")
sys.path.insert(0, r"/home/wags/Documents/Speechify/reveng/spfy4/tools/voicebuild")
from vb_stemclass import stem_is_synth  # noqa: E402
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import vb_vin as V              # noqa: E402
import vb_listen as L           # noqa: E402
import vb_prsl as P             # noqa: E402
from vb_runlevel import units_of, names_of, resolve   # noqa: E402


def main():
    spec = sys.argv[1] if len(sys.argv) > 1 else r"/home/wags/ctmp/crsmara_cov518"
    d, stem = resolve(spec)
    riff = V.Riff(V.read_encoded(d / f"{stem}.vin"))

    # uid -> the smallest pool it is listed in. Smallest, not mean: a unit that
    # is the only option ANYWHERE is carrying real weight even if it also sits
    # in a crowded group.
    best = {}
    for key, cands in P.decode_prsl(riff.get(b"prsl")):
        l, r = key // 10000, key % 100
        if l >= 92 or r >= 92:
            continue
        n = len(cands)
        for u in cands:
            if u not in best or n < best[u]:
                best[u] = n
    print(f"  {len(best):,} units listed in a real context group")

    fi = units_of(spec)
    names = names_of(spec)
    per = defaultdict(lambda: [0, 0.0, 0])      # units, value, starved units
    for u, n in best.items():
        if u >= len(fi):
            continue
        f = int(fi[u])
        if f >= len(names):
            continue
        stem_name = names[f].split("~")[0]
        e = per[stem_name]
        e[0] += 1
        e[1] += 1.0 / (1.0 + n)
        e[2] += (n <= 5)

    syn = {k: v for k, v in per.items() if stem_is_synth(k)}
    real = {k: v for k, v in per.items() if not stem_is_synth(k)}
    print(f"  {len(syn):,} synthetic recordings, {len(real):,} real")

    def summarise(tag, dd):
        if not dd:
            return
        v = np.array([x[1] for x in dd.values()])
        u = np.array([x[0] for x in dd.values()], float)
        s = np.array([x[2] for x in dd.values()], float)
        print(f"  {tag:<12s} value/rec mean {v.mean():>7.2f}  "
              f"median {np.median(v):>7.2f}  units/rec {u.mean():>6.0f}  "
              f"starved units/rec {s.mean():>6.1f}")
    summarise("real", real)
    summarise("synthetic", syn)

    rows = sorted(syn.items(), key=lambda kv: kv[1][1])
    out = Path(r"/home/wags/ctmp/vocab_gap/st2_value.txt")
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8") as f:
        for k, (n, val, st) in rows:
            f.write(f"{k}\t{n}\t{val:.4f}\t{int(st)}\n")

    vals = np.array([x[1][1] for x in rows])
    for pct in (10, 25, 50):
        cut = int(len(rows) * pct / 100)
        drop = rows[:cut]
        lost = sum(x[1][2] for x in drop)
        tot_starved = sum(x[2] for x in syn.values())
        print(f"  drop the weakest {pct:>2d}% ({cut:>4d} recordings): "
              f"{100.0*sum(x[1][1] for x in drop)/vals.sum():>5.1f}% of "
              f"synthetic value, {lost:>5d} of {tot_starved} starved-context "
              f"units ({100.0*lost/max(tot_starved,1):.1f}%)")
    print(f"\n  wrote {len(rows)} rows -> {out}")
    print(f"  weakest 5: " + ", ".join(k for k, _ in rows[:5]))
    print(f"  strongest 5: " + ", ".join(k for k, _ in rows[-5:]))


if __name__ == "__main__":
    main()
