#!/usr/bin/env python3
"""Recompute the f0tr CART leaves from OUR units, keeping Tom's tree structure.

This is the same operation `build_voice_pipeline` already performs for `durt`,
applied to the tree it deliberately leaves alone. Leaving it alone was correct
while our f0 bytes were absent or mapped onto tom's distribution. It stops
being correct once they carry our MEASURED pitch, because the absolute F0 cost
is then

    cost = ((our_f0_start - tom_leaf_mean) * tom_leaf_inv_sd)^2 * ABS_F0_WEIGHT

-- our voice scored against his contour. `vb_f0tr_probe.py` measures that
misfit at |mean| 5.07 stored-byte units against a tree whose ENTIRE leaf
spread is 5.21, i.e. the systematic error is the size of the signal. That is
the "Tom drag" behind the old 40.3% result, and it is what this removes.

⚠ THE TREE STRUCTURE AND QUESTIONS STAY TOM'S. Only the 55 leaf statistics
move. The tree asks which prosodic context a slot is in; that mapping is a
property of English, and we have no basis to re-derive it. What is voice-
specific is the pitch each context implies, which is exactly mean and inv_sd.

⚠ f0tr IS ONE TREE, not 47. durt is indexed by phone and copying that shape
routes only the pc==0 units -- 1% of the inventory, with every leaf statistic
computed from it.

Leaves below --min-samples keep Tom's value: a leaf recomputed from three
units is noise, and noise in a target is worse than a wrong constant.

    python vb_f0tr_apply.py --voice donnaf0a                  # report
    python vb_f0tr_apply.py --voice donnaf0a --name donnaf0t --out <dir>
"""
import argparse
import os
import shutil
import struct
import sys
from collections import defaultdict

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import REPO  # noqa: E402
import vb_vin as V      # noqa: E402
import vb_listen as L   # noqa: E402

sys.path.insert(0, str(REPO / "reveng"))
import build_voice_pipeline as BP  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def recompute_f0tr(f0tr_bytes, uf, f0s, min_samples=50, quiet=False):
    """Patch leaf mean + inv_sd from `f0s` (per-unit f0_start). -> (bytes, n).

    Split out of main() so a composite patcher can run it on IN-MEMORY f0
    values: the leaves must be derived from the f0 bytes that will actually
    ship, and re-reading the voice off disk would use the pre-patch ones.
    """
    f0tr = bytearray(f0tr_bytes)
    trees = BP.find_tree_sub_chunks(bytes(f0tr))
    ques = BP.find_ques_in_chunk(bytes(f0tr))
    if len(trees) != 1:
        raise SystemExit(f"expected 1 f0tr tree, found {len(trees)}")
    tds, tsz = trees[0]
    nodes, _lp = BP.parse_tree_with_offsets(bytes(f0tr[tds:tds + tsz]))
    leaves = [nd for nd in nodes if nd["t"] == "L"]

    vals = defaultdict(list)
    for uid in range(uf["n_units"]):
        if f0s[uid] == 0:
            continue
        feats = {1: int(uf["syl_type"][uid]),
                 2: int(uf["syl_in_phrase"][uid]),
                 3: int(uf["phone_left"][uid]),
                 4: int(uf["phone_right"][uid]),
                 5: int(uf["word_in_phrase"][uid]),
                 8: int(uf["phone_in_syl"][uid])}
        vals[BP.traverse_tree(nodes, ques, feats)].append(float(f0s[uid]))

    tv = np.array([nd["var"] for nd in leaves])
    n_new, shifts = 0, []
    for nd in leaves:
        s = vals.get(nd["i"], [])
        if len(s) < min_samples:
            continue
        arr = np.array(s)
        sd = float(arr.std())
        new_var = 1.0 / sd if sd > 1e-3 else float(tv.max())
        new_var = float(np.clip(new_var, tv.min(), tv.max()))
        struct.pack_into("<f", f0tr, tds + nd["mean_off"], float(arr.mean()))
        struct.pack_into("<f", f0tr, tds + nd["var_off"], new_var)
        shifts.append(float(arr.mean()) - nd["mean"])
        n_new += 1
    if not quiet:
        sv = np.array(shifts) if shifts else np.array([0.0])
        print(f"  f0tr: {n_new}/{len(leaves)} leaves recomputed from "
              f"{sum(len(v) for v in vals.values()):,} voiced units, "
              f"|mean shift| {np.abs(sv).mean():.2f}")
    return bytes(f0tr), n_new


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", default="donnaf0a")
    ap.add_argument("--min-samples", type=int, default=50)
    ap.add_argument("--name", default=None)
    ap.add_argument("--out", default=None)
    a = ap.parse_args()

    d = L.VOICES[a.voice]
    raw_vin = V.read_encoded(d / f"{a.voice}.vin")
    riff = V.Riff(raw_vin)
    f0tr = bytearray(riff.get(b"f0tr"))
    if not f0tr:
        print(f"{a.voice}: no f0tr chunk")
        return 1

    trees = BP.find_tree_sub_chunks(bytes(f0tr))
    ques = BP.find_ques_in_chunk(bytes(f0tr))
    if len(trees) != 1:
        print(f"⚠ expected 1 f0tr tree, found {len(trees)} -- routing would "
              f"need a per-phone index. Refusing.")
        return 2
    tds, tsz = trees[0]
    nodes, _lp = BP.parse_tree_with_offsets(bytes(f0tr[tds:tds + tsz]))
    leaves = [nd for nd in nodes if nd["t"] == "L"]
    print(f"f0tr: 1 tree, {len(ques)} questions, {len(leaves)} leaves")

    vin_bytes = bytes(raw_vin)
    uf = BP.load_unit_features(vin_bytes)
    n = uf["n_units"]
    unit_ds = None
    for tag, ds, sz in BP.riff_chunks(vin_bytes, 12):
        if tag == b"unit":
            for t2, d2, s2 in BP.riff_chunks(vin_bytes, ds, ds + sz):
                if t2 == b"data" and s2 == n * BP.UNIT_SIZE:
                    unit_ds = d2
    f0s = np.frombuffer(vin_bytes, dtype=np.uint8, count=n * BP.UNIT_SIZE,
                        offset=unit_ds).reshape(n, BP.UNIT_SIZE)[:, 0x10]

    vals = defaultdict(list)
    for uid in range(n):
        if f0s[uid] == 0:
            continue
        feats = {1: int(uf["syl_type"][uid]),
                 2: int(uf["syl_in_phrase"][uid]),
                 3: int(uf["phone_left"][uid]),
                 4: int(uf["phone_right"][uid]),
                 5: int(uf["word_in_phrase"][uid]),
                 8: int(uf["phone_in_syl"][uid])}
        vals[BP.traverse_tree(nodes, ques, feats)].append(float(f0s[uid]))
    print(f"  routed {sum(len(v) for v in vals.values()):,} voiced units into "
          f"{len(vals)} leaves")

    tv = np.array([nd["var"] for nd in leaves])
    print(f"  tom leaf inv_sd range [{tv.min():.4f} .. {tv.max():.4f}]")

    n_new, n_keep, shifts = 0, 0, []
    for nd in leaves:
        s = vals.get(nd["i"], [])
        if len(s) < a.min_samples:
            n_keep += 1
            continue
        arr = np.array(s)
        new_mean = float(arr.mean())
        sd = float(arr.std())
        # inv_sd, clamped into tom's own observed range: a leaf where our
        # units happen to agree closely would otherwise get a huge multiplier
        # and dominate the whole cost.
        new_var = 1.0 / sd if sd > 1e-3 else float(tv.max())
        new_var = float(np.clip(new_var, tv.min(), tv.max()))
        struct.pack_into("<f", f0tr, tds + nd["mean_off"], new_mean)
        struct.pack_into("<f", f0tr, tds + nd["var_off"], new_var)
        shifts.append(new_mean - nd["mean"])
        n_new += 1
    sv = np.array(shifts) if shifts else np.array([0.0])
    print(f"  {n_new} leaves recomputed, {n_keep} kept (< {a.min_samples} "
          f"units)")
    print(f"  mean shift: median {np.median(sv):+.2f}, "
          f"p10 {np.percentile(sv, 10):+.2f}, p90 {np.percentile(sv, 90):+.2f}"
          f", |mean| {np.abs(sv).mean():.2f}")

    if not a.name:
        print("\nreport only -- pass --name and --out to write")
        return 0

    assert riff.set(b"f0tr", bytes(f0tr))
    outdir = os.path.join(a.out or str(d.parent), a.name)
    os.makedirs(outdir, exist_ok=True)
    V.write_encoded(os.path.join(outdir, f"{a.name}.vin"), riff.to_bytes())
    for ext, tgt in ((f"{a.voice}8.vdb", f"{a.name}8.vdb"),
                     (f"{a.voice}.vcf", f"{a.name}.vcf"),
                     (f"{a.voice}.keys", f"{a.name}.keys")):
        src = d / ext
        if not src.is_file():
            continue
        dst = os.path.join(outdir, tgt)
        if os.path.exists(dst):
            os.remove(dst)
        try:
            os.link(str(src), dst)
        except OSError:
            shutil.copy2(str(src), dst)
    print(f"\n-> {outdir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
