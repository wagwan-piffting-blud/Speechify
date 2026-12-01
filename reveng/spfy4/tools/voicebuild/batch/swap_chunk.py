"""Graft one VIN chunk from a donor arm onto a recipient, as a controlled test.

Written to answer one question: the Qwen swap moved the DP off the contiguous
run that carries the "NAtional" rise -- was that the DURATION TREE, which the
faster synthetic renders pull shorter, or the preselection pools and join
prices?

Grafting the control arm's `durt` onto the Qwen arm changes the duration target
and NOTHING else. If the accent comes back, the tree is the cause and the fix
is to fit `durt` on her real recordings instead of a corpus diluted by
synthetics. If it does not, the tree is exonerated and the cause is upstream in
selection.

The VDB is hard-linked, so the arm costs a VIN and the inventory is not merely
identical -- it is the same blocks on disk.
"""
import os
import sys
import shutil
import argparse
from pathlib import Path

HERE = r"/home/wags/Documents/Speechify/reveng/spfy4/tools/voicebuild"
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

import vb_vin as V  # noqa: E402


def stem_of(d):
    return sorted(Path(d).glob("*.vin"))[0].stem


def link(src, dst):
    dst = Path(dst)
    if dst.exists():
        dst.unlink()
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", required=True, help="recipient arm dir")
    ap.add_argument("--donor", required=True, help="arm to take the chunk from")
    ap.add_argument("--chunk", action="append", required=True,
                    help="FOURCC, e.g. durt (repeatable)")
    ap.add_argument("--name", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    vd, dd = Path(a.voice), Path(a.donor)
    vs, ds = stem_of(vd), stem_of(dd)
    riff = V.Riff(V.read_encoded(vd / f"{vs}.vin"))
    dref = V.Riff(V.read_encoded(dd / f"{ds}.vin"))

    for cc in a.chunk:
        tag = cc.encode()
        old, new = riff.get(tag), dref.get(tag)
        if old is None or new is None:
            raise SystemExit(f"{cc}: missing in "
                             f"{'recipient' if old is None else 'donor'}")
        same = old == new
        print(f"{cc}: recipient {len(old):,} B, donor {len(new):,} B"
              f"{'  (already identical)' if same else ''}")
        if len(old) != len(new):
            print(f"  ⚠ length differs by {len(new) - len(old):+,} B; the "
                  f"RIFF size is recomputed, but a chunk whose length is tied "
                  f"to a count elsewhere would now disagree with it")
        assert riff.set(tag, new)

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    V.write_encoded(str(out / f"{a.name}.vin"), riff.to_bytes())
    for src, dst in ((f"{vs}8.vdb", f"{a.name}8.vdb"),
                     (f"{vs}.vcf", f"{a.name}.vcf"),
                     (f"{vs}.keys", f"{a.name}.keys")):
        p = vd / src
        if p.is_file():
            link(p, out / dst)
    print(f"-> {out}")


if __name__ == "__main__":
    main()
