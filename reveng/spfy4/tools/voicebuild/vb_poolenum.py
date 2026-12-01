#!/usr/bin/env python3
"""The COMPLETE preselection pool space, enumerated from `prsl`. No text.

`vb_poolcap.py` harvests pools by rendering text and reading SPFY_UID_DUMP, and
its text comes from `vb_corpus.json` -- the CRS weather corpus. So the pair
space the whitelist was costed over is WEATHER-SHAPED, and on general prose the
DP asks for pools that were never in it. Measured with `vb_jointail.py` over 60
prose lines: jill misses 1.7% of her splices, tom 3.3%, and we miss 59.9%. A
miss is a flat MISSING_JOIN_COST, so for six splices in ten the selector cannot
tell a good seam from a bad one, and the p90 spectral jump follows (13.3 against
~11.2 for both vendors).

⭐ THE POOL SPACE IS FINITE AND TEXT-INDEPENDENT, so nothing needs harvesting.
`spfy_derive_slice_ctx` (usel/slot_ctx.c:110-124) builds ctx5 from FIVE
CONSECUTIVE PHONES, each carrying the CENTRE SLOT'S OWN side bit:

    ctx5[i] = phone[pos + i - 2] * 2 + side

so a slot's preselection key is a plain triphone plus a side, and the whole key
space is n_phones^3 * 2. `spfy_prsl_lookup` is an exact binary search with the
fallback chain at spfy_synth.c:3709-3736:

    exact        (2a+s, 2b+s, 2c+s)
    one-sided    side 1 -> (92, c, r)      side 0 -> (l, c, 92)
    centre only  (92, c, 92)

Resolve every context through that chain and you have every pool the engine can
ever hand the DP. Adjacency follows from the slot order, which is rigid:

    MID       (a,b,c) side 0  ->  (a,b,c) side 1     the two halves of one phone
    BOUNDARY  (a,b,c) side 1  ->  (b,c,d) side 0     for every phone d

⚠ THE BOUNDARY-PIN SLOTS ARE NOT PRESELECTED. spfy_synth.c:3702 hands a phrase's
first and last half-phone a pool of exactly ONE unit -- 0 and n_units-1 -- so
the joins into and out of them exist and are invisible to any pool harvest.
They are added here explicitly.

Emits the same VBPL file `vb_hash_cost <vin> <vdb> <keys> out.chunk pools.bin`
already reads, so nothing downstream changes.

    py vb_poolenum.py crsmara2s --out /home/wags/ctmp/crsmara2s_poolenum.bin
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

from paths import SCRATCH          # noqa: E402
import vb_vin as V                 # noqa: E402
import vb_listen as L              # noqa: E402
import vb_prsl as P                # noqa: E402
import vb_build1                   # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

HP_BOUND = 92


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("voice", nargs="?", default="crsmara2s")
    ap.add_argument("--out", default=None)
    ap.add_argument("--max-pool", type=int, default=0,
                    help="drop adjacencies whose LEFT pool is bigger than "
                         "this (0 = no limit); the widest fallback pools "
                         "dominate the cross product")
    a = ap.parse_args()
    out = a.out or str(SCRATCH / f"{a.voice}_poolenum.bin")

    d = L.VOICES[a.voice]
    riff = V.Riff(V.read_encoded(d / f"{a.voice}.vin"))
    ver, ud = V.unit_version(riff)
    n_units = len(ud) // V.UNIT_LAYOUT[ver]["size"]
    groups = dict(P.decode_prsl(riff.get(b"prsl")))
    idx = vb_build1.phone_index(riff.get(b"feat"))
    n_phones = max(idx.values()) + 1
    pau = idx.get("pau")
    print(f"{a.voice}: {n_units:,} units, {len(groups):,} prsl groups, "
          f"{n_phones} phones (pau={pau})")

    # ---- resolve every (a, b, c, side) through the engine's own chain ----
    pools, pindex = [], {}

    def intern(uids):
        if not uids:
            return None
        key = uids if isinstance(uids, tuple) else tuple(uids)
        k = pindex.get(key)
        if k is None:
            k = len(pools)
            pindex[key] = k
            pools.append(key)
        return k

    resolved = {}
    n_exact = n_one = n_both = n_none = 0
    for s in (0, 1):
        for b in range(n_phones):
            cb = b * 2 + s
            for aa in range(n_phones):
                la = aa * 2 + s
                for c in range(n_phones):
                    rc = c * 2 + s
                    g = groups.get(la * 10000 + cb * 100 + rc)
                    if g:
                        n_exact += 1
                    else:
                        if s:
                            g = groups.get(HP_BOUND * 10000 + cb * 100 + rc)
                        else:
                            g = groups.get(la * 10000 + cb * 100 + HP_BOUND)
                        if g:
                            n_one += 1
                        else:
                            g = groups.get(HP_BOUND * 10000 + cb * 100
                                           + HP_BOUND)
                            if g:
                                n_both += 1
                            else:
                                n_none += 1
                                continue
                    resolved[(aa, b, c, s)] = intern(g)
    tot = n_exact + n_one + n_both + n_none
    print(f"  contexts {tot:,}: exact {n_exact:,} "
          f"({100.0 * n_exact / tot:.1f}%), one-sided {n_one:,}, "
          f"centre-only {n_both:,}, EMPTY {n_none:,}")
    print(f"  -> {len(pools):,} distinct pools")

    # ---- adjacency, at POOL level so the dedup happens before the C side ----
    adj = set()
    for (aa, b, c, s), pl in resolved.items():
        if s == 0:
            pr = resolved.get((aa, b, c, 1))       # MID: the same phone
            if pr is not None:
                adj.add((pl, pr))
        else:
            for dd in range(n_phones):             # BOUNDARY: any next phone
                pr = resolved.get((b, c, dd, 0))
                if pr is not None:
                    adj.add((pl, pr))

    # ⚠ the pinned slots, which no pool harvest can see (spfy_synth.c:3702).
    pin_first = intern((0,))
    pin_last = intern((n_units - 1,))
    if pau is not None:
        for (aa, b, c, s), pk in resolved.items():
            if s == 1 and b == pau:
                adj.add((pin_first, pk))
            if s == 0 and b == pau:
                adj.add((pk, pin_last))
    # A one-phone phrase pins both ends.
    adj.add((pin_first, pin_last))

    if a.max_pool:
        before = len(adj)
        adj = {(l, r) for l, r in adj if len(pools[l]) <= a.max_pool}
        print(f"  --max-pool {a.max_pool}: {before:,} -> {len(adj):,} "
              f"adjacencies")

    sizes = np.array([len(p) for p in pools])
    ops = sum(len(pools[l]) * len(pools[r]) for l, r in adj)
    inv = sum(len(pools[r]) for _l, r in adj)
    print(f"  {len(adj):,} distinct adjacencies   pools median "
          f"{np.median(sizes):,.0f} max {sizes.max():,}")
    print(f"  cross product for C: {ops:,} evaluations "
          f"({inv:,} inverted entries, {inv * 4 / 1e6:,.0f} MB)")

    # right units that no adjacency can reach are units the whitelist can
    # never price -- report them rather than discovering it as a miss later
    reach = set()
    for _l, r in adj:
        reach.update(pools[r])
    print(f"  right-reachable units: {len(reach):,} of {n_units:,} "
          f"({100.0 * len(reach) / n_units:.1f}%)")

    with open(out, "wb") as f:
        f.write(b"VBPL")
        f.write(struct.pack("<I", len(pools)))
        for p in pools:
            f.write(struct.pack("<I", len(p)))
            f.write(np.asarray(p, dtype="<u4").tobytes())
        f.write(struct.pack("<I", len(adj)))
        for l, r in sorted(adj):
            f.write(struct.pack("<II", l, r))
    print(f"  wrote {out} ({os.path.getsize(out):,} B)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
