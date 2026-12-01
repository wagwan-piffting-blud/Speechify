#!/usr/bin/env python3
"""Re-price a pairs.bin by WHERE the splice lands. Voice data, not engine code.

A join (l -> r) cuts MID-PHONE when r is a second half and at a PHONE BOUNDARY
when r is a first half. The user's ear says the boundary cut is clean and the
mid-vowel cut is the "p-an" defect, but nothing in the engine knows that: the
hash-miss branch charges a flat MISSING_JOIN_COST either way, and a whitelisted
join costs whatever cells_B says.

⛔ THE VENDORS DO NOT PRICE THIS. Measured on their shipped chunks, the
mid-phone/boundary median cost ratio is tom 0.813 and jill 0.878 -- they price
mid-phone LOWER, which is just what a raw spectral distance gives, since two
frames inside one phone resemble each other more than two frames across a
boundary. crsmara2 already sits at 1.102 and the seam did not move.

So this is OUR policy, not a reconstruction of theirs, and it is legitimate for
one reason: cells_B is per-voice DATA. Real Speechify 3.0.5 reads it and
behaves accordingly, so nothing here is exclusive to spfy. The vendors avoid
mid-vowel cuts by owning inventory that does not need them; we cannot, so we
pay for them instead.

⚠ STAY BELOW MISSING_JOIN_COST (1000). A multiplier large enough to exceed it
turns a priced join into a worse-than-miss one and the DP starts preferring
genuinely absent joins. Target costs sit near 30 and the boundary alternative
in the "per" case was 0.65 dearer on target, so a mid-phone premium of a few
tens is the working range.

    py vb_hashprice.py --voice crsmara2 --in merged.bin --out priced.bin \\
        --midphone-mult 25
"""
import argparse
import os
import struct
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

import vb_vin as V     # noqa: E402
import vb_listen as L  # noqa: E402
import vb_prsl as P    # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def sides(voice):
    """half-phone side per unit, from the prsl centre (feat space).

    ⚠ NOT from `phone_center`: that field is in LABL space and the two orders
    differ for tom-derived voices on five phones.
    """
    d = L.VOICES[voice]
    riff = V.Riff(V.read_encoded(d / f"{voice}.vin"))
    ver, ud = V.unit_version(riff)
    n = len(ud) // V.UNIT_LAYOUT[ver]["size"]
    s = np.full(n, -1, dtype=np.int8)
    for key, cands in P.decode_prsl(riff.get(b"prsl")):
        c = (key // 100) % 100
        for u in cands:
            if u < n and s[u] < 0:
                s[u] = c & 1
    return s, n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", default="crsmara2")
    ap.add_argument("--in", dest="src", required=True)
    ap.add_argument("--out", dest="dst", required=True)
    ap.add_argument("--per-left", type=int, default=0,
                    help="keep this many cheapest OUTGOING joins per left "
                         "unit (see the symmetric-selection note)")
    ap.add_argument("--per-right", type=int, default=0,
                    help="keep this many cheapest INCOMING joins per right "
                         "unit, i.e. what KBEST already does")
    ap.add_argument("--drop-midphone", action="store_true",
                    help="withhold mid-phone pairs entirely (they fall back "
                         "to MISSING_JOIN_COST) and spend the whole ~10/unit "
                         "budget on BOUNDARY joins. Diagnosed case: the DP "
                         "took a mid-vowel seam because 92240->93005 was "
                         "whitelisted while the boundary pair 92241->93006 "
                         "was a MISS -- the budget was spent on the join we "
                         "did not want.")
    ap.add_argument("--blacklist-midphone", type=float, default=None,
                    help="⭐ BLACKLIST, not whitelist. `spfy_hash_lookup` is "
                         "consulted BEFORE the miss branch and its cost is "
                         "returned verbatim with no clamp, so a stored cost "
                         "ABOVE MISSING_JOIN_COST (1000) makes that join "
                         "worse than absent. Whitelisting cannot stop a "
                         "mid-vowel seam -- the boundary pair the DP would "
                         "need does not fit in ~10/unit -- but blacklisting "
                         "the mid-vowel pair pushes it onto the boundary "
                         "path, which only has to beat 1000. "
                         "⚠ NO VENDOR DOES THIS: tom's dearest stored cost is "
                         "11.7 and jill's 15.9, and neither has a single "
                         "cost above 1000. It is legitimate voice DATA rather "
                         "than a spfy-only term, but it is ours, and it is "
                         "only safe if the real engine reads cells_B "
                         "unclamped -- VERIFY IN GHIDRA (FUN_08e8b620) BEFORE "
                         "SHIPPING.")
    ap.add_argument("--midphone-mult", type=float, default=25.0)
    ap.add_argument("--midphone-add", type=float, default=0.0)
    ap.add_argument("--cap", type=float, default=900.0,
                    help="never exceed this; MISSING_JOIN_COST is 1000 and a "
                         "priced join dearer than a miss is a bug")
    a = ap.parse_args()

    side, n_units = sides(a.voice)
    with open(a.src, "rb") as f:
        n_u, n_p = struct.unpack("<II", f.read(8))
        raw = np.frombuffer(f.read(n_p * 12), dtype=np.uint8).reshape(n_p, 12)
    l = raw[:, 0:4].copy().view("<u4").ravel()
    r = raw[:, 4:8].copy().view("<u4").ravel()
    c = raw[:, 8:12].copy().view("<f4").ravel().astype(np.float64)
    print(f"{a.src}: {n_p:,} pairs over {n_u:,} units")

    sr = np.where(r < n_units, side[np.minimum(r, n_units - 1)], -1)
    mid = sr == 1
    bnd = sr == 0
    print(f"  boundary  n={int(bnd.sum()):>9,d}  median {np.median(c[bnd]):.3f}"
          if bnd.any() else "  boundary  none")
    print(f"  mid-phone n={int(mid.sum()):>9,d}  median {np.median(c[mid]):.3f}"
          if mid.any() else "  mid-phone none")

    if a.per_left or a.per_right:
        # ⭐ SYMMETRIC SELECTION. vb_hash_cost keeps KBEST lefts per RIGHT
        # unit, so a unit can end up with ZERO outgoing joins -- and that is
        # exactly the "per" failure: 92241 (native er.1) had no whitelisted
        # boundary join into any aw.0, so continuing natively cost 1000 while
        # a foreign mid-phone splice cost ~1. Keeping the best few per LEFT as
        # well guarantees every unit has somewhere cheap to go.
        keep = np.zeros(n_p, dtype=bool)
        for field, per, name in ((r, a.per_right, "right"),
                                 (l, a.per_left, "left")):
            if not per:
                continue
            order = np.lexsort((c, field))
            f = field[order]
            newgrp = np.empty(f.size, dtype=bool)
            newgrp[0] = True
            newgrp[1:] = f[1:] != f[:-1]
            grp_start = np.maximum.accumulate(
                np.where(newgrp, np.arange(f.size), 0))
            rank = np.arange(f.size) - grp_start
            keep[order[rank < per]] = True
            print(f"  per-{name} {per}: {int(keep.sum()):,} cumulative")
        l, r, c = l[keep], r[keep], c[keep]
        n_p = int(keep.sum())
        print(f"  -> {n_p:,} pairs ({n_p / max(n_units, 1):.1f} per unit)")
        with open(a.dst, "wb") as f:
            f.write(struct.pack("<II", n_u, n_p))
            out = np.zeros((n_p, 12), dtype=np.uint8)
            out[:, 0:4] = l.view(np.uint8).reshape(n_p, 4)
            out[:, 4:8] = r.view(np.uint8).reshape(n_p, 4)
            out[:, 8:12] = c.astype("<f4").view(np.uint8).reshape(n_p, 4)
            f.write(out.tobytes())
        print(f"-> {a.dst}")
        return 0

    if a.drop_midphone:
        keep = ~mid
        l, r, c = l[keep], r[keep], c[keep]
        n_p = int(keep.sum())
        print(f"\n  dropped {int(mid.sum()):,} mid-phone pairs -> {n_p:,} "
              f"boundary pairs ({n_p / max(n_units, 1):.1f} per unit; "
              f"vendors ship ~10)")
        with open(a.dst, "wb") as f:
            f.write(struct.pack("<II", n_u, n_p))
            out = np.zeros((n_p, 12), dtype=np.uint8)
            out[:, 0:4] = l.view(np.uint8).reshape(n_p, 4)
            out[:, 4:8] = r.view(np.uint8).reshape(n_p, 4)
            out[:, 8:12] = c.astype("<f4").view(np.uint8).reshape(n_p, 4)
            f.write(out.tobytes())
        print(f"-> {a.dst}")
        return 0

    if a.blacklist_midphone is not None:
        c2 = c.copy()
        c2[mid] = a.blacklist_midphone
        print(f"\n  ⭐ BLACKLIST: {int(mid.sum()):,} mid-phone pairs set to "
              f"{a.blacklist_midphone:g}, i.e. "
              f"{a.blacklist_midphone / 1000.0:.1f}x MISSING_JOIN_COST — "
              f"the DP will now prefer a MISSING boundary join over a priced "
              f"mid-phone one.")
        print(f"     boundary pairs left priced normally "
              f"(median {np.median(c2[bnd]):.3f})" if bnd.any() else "")
        with open(a.dst, "wb") as f:
            f.write(struct.pack("<II", n_u, n_p))
            out = np.zeros((n_p, 12), dtype=np.uint8)
            out[:, 0:4] = l.view(np.uint8).reshape(n_p, 4)
            out[:, 4:8] = r.view(np.uint8).reshape(n_p, 4)
            out[:, 8:12] = c2.astype("<f4").view(np.uint8).reshape(n_p, 4)
            f.write(out.tobytes())
        print(f"-> {a.dst}")
        return 0

    c2 = c.copy()
    c2[mid] = np.minimum(c[mid] * a.midphone_mult + a.midphone_add, a.cap)
    print(f"\n  x{a.midphone_mult:g} (+{a.midphone_add:g}) on mid-phone -> "
          f"median {np.median(c2[mid]):.3f}, max {c2[mid].max():.3f}"
          if mid.any() else "")
    if mid.any() and c2[mid].max() >= 1000.0:
        print("  ⛔ a priced join now costs MORE than a miss (1000). Lower it.")
        return 1

    with open(a.dst, "wb") as f:
        f.write(struct.pack("<II", n_u, n_p))
        out = np.zeros((n_p, 12), dtype=np.uint8)
        out[:, 0:4] = l.view(np.uint8).reshape(n_p, 4)
        out[:, 4:8] = r.view(np.uint8).reshape(n_p, 4)
        out[:, 8:12] = c2.astype("<f4").view(np.uint8).reshape(n_p, 4)
        f.write(out.tobytes())
    print(f"-> {a.dst}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
