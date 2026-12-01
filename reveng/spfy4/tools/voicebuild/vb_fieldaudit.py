#!/usr/bin/env python3
"""Every unit-record field, ours against the vendors, looking for a scale bug.

The ccos table turned out to be ~2200x the vendor's magnitude, which made the
context term dwarf every other cost while looking perfectly reasonable in
isolation. That is a CLASS of bug, not a one-off: any field we generate can be
individually plausible and wrong relative to the rest of the cost function.

So compare the DISTRIBUTIONS field by field against jill and tom. A field of
ours whose spread, range, or vocabulary differs sharply from both vendors is
either a different quantity or a mis-scaled one, and either way the engine
reads it with weights tuned for theirs.

⚠ Read the % of distinct values too, not just the moments. A positional CODE
and a measurement can share a median and mean and still be unrelated -- which
is exactly the open question about f0_mid, where jill sits at median 130 sd 5.3
while her rendered F0 is 185.7 Hz.

    py vb_fieldaudit.py --voice /home/wags/ctmp/crsmara_syl_a --ref jill --ref tom
"""
import argparse
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from vb_durstat import Voice          # noqa: E402
import vb_vin as V                    # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def fields(spec):
    """{name: np array} for every field in the unit record."""
    v = Voice(spec)
    riff = V.Riff(V.read_encoded(v.vin))
    ver, ud = V.unit_version(riff)
    stride = V.UNIT_LAYOUT[ver]["size"]
    n = len(ud) // stride
    raw = np.frombuffer(ud, dtype=np.uint8, count=n * stride).reshape(n, stride)
    out = {}
    for name, off, size in V.UNIT_FIELDS[ver]:
        if name == "uid":
            continue
        if size == 1:
            out[name] = raw[:, off].astype(np.int64)
        elif size == 2:
            out[name] = (raw[:, off].astype(np.int64)
                         | (raw[:, off + 1].astype(np.int64) << 8))
        else:
            for b in range(size):
                out[f"{name}[{b}]"] = raw[:, off + b].astype(np.int64)
    return v.label, ver, out


def line(tag, a):
    nz = a[a != 0]
    return (f"{tag:<16s} n={a.size:>7d} zero {100.0*(a==0).mean():5.1f}% "
            f"distinct {len(np.unique(a)):>5d}  "
            f"min {a.min():>6d} med {int(np.median(a)):>6d} "
            f"p90 {int(np.percentile(a,90)):>6d} max {a.max():>6d}  "
            f"mean {a.mean():>8.2f} sd {a.std():>7.2f}"
            + (f"  nz-med {int(np.median(nz)):>5d}" if nz.size else ""))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", required=True)
    ap.add_argument("--ref", action="append", default=["jill"])
    ap.add_argument("--only", default=None, help="comma list of field names")
    a = ap.parse_args()

    arms = [fields(a.voice)] + [fields(r) for r in a.ref]
    names = [n for n in arms[0][2] if all(n in x[2] for x in arms)]
    if a.only:
        want = {w.strip() for w in a.only.split(",")}
        names = [n for n in names if n in want]
    for lab, ver, _f in arms:
        print(f"  {lab}: unit v{ver}")
    for nm in names:
        print(f"\n=== {nm} ===")
        for lab, _ver, f in arms:
            print("  " + line(lab, f[nm]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
