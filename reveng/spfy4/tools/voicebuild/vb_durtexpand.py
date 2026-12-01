#!/usr/bin/env python3
"""Restore the durt leaves' CONTRAST without moving the overall level.

`SPFY_DURT_SCALE` is the wrong shape: it multiplies every leaf, so the units
that were already right get lengthened alongside the ones that were short --
audible as "some units messed up, 1.6x is that three times worse".

`vb_durtcmp` says what the right shape is. Against jill, whose tree ours IS
(same topology, same questions, her leaf variances byte-identical):

    r     = +0.742     our leaves AGREE with hers about which contexts are long
    slope =  0.552     we express barely half her contrast
    p90-p10 51.8 ms vs her 71.6

Same shape, compressed. So the correction is an expansion about our OWN mean:

    new = gmean + k * (mean - gmean)

At k = 1/slope the long contexts get longer, the short get shorter, and every
leaf already at the middle -- the majority -- does not move at all. That is
exactly "lengthen only what needs lengthening".

⚠ THE CONTRAST IS REAL IN THE CORPUS, WHICH IS WHY EXPANDING IS NOT INVENTION.
`vb_finalfix` measured our corpus lengthening phrase-final phones by +50.5%
against jill's realized +48.9% on the same text. The flattening entered at the
tree fit, not in the recordings, so this restores something the data has.

⛔ IT CANNOT CREATE CONTRAST THAT ISN'T THERE. r = 0.742, not 1.0: about half
the leaf-to-leaf variance is agreement and the rest is noise, and expansion
amplifies both. That is why `--k` is a listening decision, not a fitted
constant, and why the report prints the post-patch slope as its own check.

    py vb_durtexpand.py --voice /home/wags/ctmp/crsmara_gap2            # report only
    py vb_durtexpand.py --voice /home/wags/ctmp/crsmara_gap2 --k 1.8 \\
        --name crsmara --out /home/wags/ctmp/crsmara_dx18
"""
import argparse
import os
import shutil
import struct
import sys
from pathlib import Path

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import REPO          # noqa: E402
import vb_vin as V              # noqa: E402
import vb_listen as L           # noqa: E402

sys.path.insert(0, str(REPO / "reveng"))
import build_voice_pipeline as BP   # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def resolve(spec):
    d = L.VOICES.get(spec)
    if d is not None:
        return Path(d), spec
    p = Path(spec)
    vins = sorted(p.glob("*.vin"))
    if len(vins) != 1:
        raise SystemExit(f"{spec}: expected one .vin, found {len(vins)}")
    return p, vins[0].stem


def leaf_means(body):
    """[(tree_data_start, node)] for every leaf, in chunk order."""
    out = []
    for tds, tsz in BP.find_tree_sub_chunks(bytes(body)):
        nodes, _lp = BP.parse_tree_with_offsets(bytes(body[tds:tds + tsz]))
        for nd in nodes:
            if nd["t"] == "L":
                out.append((tds, nd))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", required=True)
    ap.add_argument("--ref", default="jill")
    ap.add_argument("--k", type=float, default=None,
                    help="expansion factor about our own mean; overrides "
                         "--match")
    ap.add_argument("--match", choices=("spread", "slope"), default="spread",
                    help="spread = k puts our p90-p10 on the reference's, the "
                         "conservative target and the default. slope = k is "
                         "1/slope, the full regression correction, which "
                         "OVERSHOOTS the reference's spread because our "
                         "leaf-to-leaf noise is expanded along with the signal")
    ap.add_argument("--name", default=None)
    ap.add_argument("--out", default=None)
    a = ap.parse_args()

    vd, stem = resolve(a.voice)
    riff = V.Riff(V.read_encoded(vd / f"{stem}.vin"))
    durt = bytearray(riff.get(b"durt"))
    leaves = leaf_means(durt)
    mo = np.array([nd["mean"] for _t, nd in leaves])

    rd, rstem = resolve(a.ref)
    rriff = V.Riff(V.read_encoded(rd / f"{rstem}.vin"))
    rl = leaf_means(bytearray(rriff.get(b"durt")))
    if len(rl) != len(leaves):
        raise SystemExit(f"topology differs: {len(leaves)} vs {len(rl)} leaves "
                         f"-- this tool needs ours to BE the reference's tree")
    mr = np.array([nd["mean"] for _t, nd in rl])

    slope = float(np.polyfit(mr, mo, 1)[0])
    r = float(np.corrcoef(mo, mr)[0, 1])
    spread_o = float(np.percentile(mo, 90) - np.percentile(mo, 10))
    spread_r = float(np.percentile(mr, 90) - np.percentile(mr, 10))
    if a.k is not None:
        k = a.k
    elif a.match == "slope":
        k = 1.0 / max(slope, 1e-6)
    else:
        k = spread_r / max(spread_o, 1e-6)
    g = float(mo.mean())
    new = g + k * (mo - g)

    # ⚠ Clamp into the REFERENCE's own observed leaf range. Expansion is
    # linear and unbounded; a leaf already at our extreme would otherwise be
    # pushed past any duration the vendor's tree ever predicts.
    lo, hi = float(mr.min()), float(mr.max())
    n_clip = int(((new < lo) | (new > hi)).sum())
    new = np.clip(new, lo, hi)

    print(f"durt: {len(leaves)} leaves   ref {rstem}")
    print(f"  before  r {r:+.3f}  slope {slope:.3f}  "
          f"p90-p10 {np.percentile(mo,90)-np.percentile(mo,10):.1f} ms "
          f"(ref {np.percentile(mr,90)-np.percentile(mr,10):.1f})")
    print(f"  k = {k:.3f} about our mean {g:.1f} ms, "
          f"{n_clip} leaves clipped into the ref's [{lo:.0f}, {hi:.0f}] range")
    nslope = float(np.polyfit(mr, new, 1)[0])
    print(f"  after   slope {nslope:.3f}  "
          f"p90-p10 {np.percentile(new,90)-np.percentile(new,10):.1f} ms")
    d = new - mo
    # The point of the exercise: most leaves must barely move.
    print(f"  leaf shift: |d| median {np.median(np.abs(d)):.1f} ms, "
          f"{100.0*float((np.abs(d) < 5).mean()):.1f}% move under 5 ms, "
          f"{100.0*float((np.abs(d) > 20).mean()):.1f}% move over 20 ms")
    print(f"              longest leaf {mo.max():.1f} -> {new[mo.argmax()]:.1f}"
          f", shortest {mo.min():.1f} -> {new[mo.argmin()]:.1f}")

    if not a.name:
        print("\nreport only -- pass --name and --out to write")
        return 0

    for (tds, nd), m in zip(leaves, new):
        struct.pack_into("<f", durt, tds + nd["mean_off"], float(m))
    assert riff.set(b"durt", bytes(durt))
    outdir = Path(a.out or str(vd.parent)) / a.name if a.out is None \
        else Path(a.out)
    outdir.mkdir(parents=True, exist_ok=True)
    V.write_encoded(str(outdir / f"{a.name}.vin"), riff.to_bytes())
    for src_ext, dst_ext in ((f"{stem}8.vdb", f"{a.name}8.vdb"),
                             (f"{stem}.vcf", f"{a.name}.vcf"),
                             (f"{stem}.keys", f"{a.name}.keys")):
        src = vd / src_ext
        if not src.is_file():
            continue
        dst = outdir / dst_ext
        if dst.exists():
            dst.unlink()
        try:
            os.link(str(src), str(dst))
        except OSError:
            shutil.copy2(str(src), str(dst))
    print(f"\n-> {outdir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
