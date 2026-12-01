#!/usr/bin/env python3
"""Generate a `prsl` preselection chunk for a built voice.

A unit's context is not stored -- it is its NEIGHBOURS. Units are laid out
consecutively within a recording, so for each uid the triphone key is

    left   = hp_class[uid-1]  if uid-1 is in the same recording else 92
    centre = hp_class[uid]
    right  = hp_class[uid+1]  if uid+1 is in the same recording else 92

92 is the boundary marker: `spfy_synth.c` computes `hp_bound =
n_phones * 2` = 92, and Tom's real prsl uses left/right values 0..92 while
centre only ever reaches 91.

⚠ This does NOT try to reproduce a vendor pool. Tom's pools are supersets --
one group holds units of both uid parities, so they are not "the units whose
hp_class is the key's centre". What this builds is the exact-context pool,
which is the thing preselection is FOR; the engine's own fallbacks widen it at
runtime when a context is unseen.

Run against tom first: generating from Tom's units and diffing against Tom's
shipped prsl says how much of a real pool this construction recovers, which is
the only honest way to know what we are shipping.

    python vb_prsl_gen.py --voice tom --check
    python vb_prsl_gen.py --vin <built.vin> --write
"""
import argparse
import os
import struct
import sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import REPO  # noqa: E402
import vb_vin as V  # noqa: E402
import vb_prsl as P  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

BOUNDARY = 92


def hp_and_file(vin_riff):
    """(hp_class[], file_idx[]) for every unit."""
    ver, data = V.unit_version(vin_riff)
    lay = V.UNIT_LAYOUT[ver]
    stride = lay["size"]
    n = len(data) // stride
    l2f = P.labl_to_feat(vin_riff)
    hp = [0] * n
    fi = [0] * n
    off_pc = lay["pc"]
    for uid in range(n):
        base = uid * stride
        pc = data[base + off_pc]
        ph = l2f.get(pc, pc)
        hp[uid] = ph * 2 + (uid & 1)
        fi[uid] = struct.unpack_from("<H", data, base + 4)[0]
    return hp, fi, n


def build_groups(hp, fi, n):
    """key -> sorted candidate uids, from actual unit adjacency."""
    buckets = defaultdict(list)
    for uid in range(n):
        left = hp[uid - 1] if uid > 0 and fi[uid - 1] == fi[uid] else BOUNDARY
        right = hp[uid + 1] if uid + 1 < n and fi[uid + 1] == fi[uid] \
            else BOUNDARY
        buckets[left * 10000 + hp[uid] * 100 + right].append(uid)
    return sorted(buckets.items())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", default=None)
    ap.add_argument("--vin", default=None)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()

    vin_p = (REPO / "en-US" / a.voice / f"{a.voice}.vin") if a.voice \
        else (None if not a.vin else __import__("pathlib").Path(a.vin))
    if vin_p is None or not vin_p.is_file():
        print("pass --voice <name> or --vin <path>", file=sys.stderr)
        return 1

    r = V.Riff(V.read_encoded(vin_p))
    hp, fi, n = hp_and_file(r)
    groups = build_groups(hp, fi, n)
    n_cand = sum(len(c) for _k, c in groups)
    print(f"{vin_p.name}: {n:,} units -> {len(groups):,} context groups, "
          f"{n_cand:,} candidate slots")
    print(f"  every unit appears exactly once: {n_cand == n}")

    if a.check:
        real = P.decode_prsl(r.get(b"prsl"))
        rk = {k for k, _c in real}
        ok = {k for k, _c in groups}
        inter = rk & ok
        print(f"\n  shipped prsl: {len(real):,} groups, "
              f"{sum(len(c) for _k, c in real):,} slots")
        print(f"  keys ours∩theirs {len(inter):,}   "
              f"ours-only {len(ok-rk):,}   theirs-only {len(rk-ok):,}")
        print(f"  key recall: {100.0*len(inter)/max(len(rk),1):.1f}% of "
              f"shipped keys are reproduced by pure adjacency")
        real_map = {k: set(c) for k, c in real}
        cov = tot = 0
        for k, c in groups:
            if k in real_map:
                cov += len(set(c) & real_map[k])
                tot += len(c)
        print(f"  of our candidates in shared keys, "
              f"{100.0*cov/max(tot,1):.1f}% are also in the shipped group")
        print("\n  ⚠ Low overlap is EXPECTED and is not a failure: the vendor "
              "pools are supersets built by a rule we have not recovered.\n"
              "     What matters for a NEW voice is that every unit is "
              "reachable from its own context, which the line above confirms.")

    if a.write:
        blob = P.encode_prsl(groups)
        if not r.set(b"prsl", blob):
            print("no prsl chunk to replace", file=sys.stderr)
            return 1
        out = r.to_bytes()
        r.declared = len(out) - 8
        V.write_encoded(vin_p, r.to_bytes())
        print(f"\n  wrote {len(blob):,} B of prsl into {vin_p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
