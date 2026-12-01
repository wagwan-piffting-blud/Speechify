"""Describe the RS4 `useld` 10-byte unit record, which was never examined.

`useld_vs_vin.py` described only the N x 20 table and labelled its lanes 0-2 a
"24-bit offset/index". ⚠ That label was HARDCODED in `describe()` (`elif k < 3`)
and never tested. `codsb_frame_size.py` falsified it: divisibility by every
candidate frame size sits exactly at chance (3.63% vs 3.57% expected), and the
frame-index reading overshoots the codsb body by 7.8-13.6x. Those lanes are
415,311-distinct over 420,109 units, i.e. high-entropy payload.

`FUN_10005b60` shows a unit's audio is fetched as

    brk_DataMap(handle, hdrlen + offset, length, ...)

so SOMETHING carries (offset, length). The N x 10 table is the remaining
candidate and its lanes 0-2 hold only 5,660 distinct values, which is the right
shape for a structured field rather than payload.

Every lane is described under several widths, and each candidate offset field
is tested against the two things it must satisfy:

    * monotone non-decreasing over units (an inventory is laid out in order)
    * max value consistent with the 60,504,808-byte body under SOME frame size

⚠ No lane role is assumed here. Roles are printed only where a test passes.
"""
import argparse
import json
import struct
import sys
from pathlib import Path

import numpy as np

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DATA = Path(__file__).resolve().parent.parent / "data"
USELD = r"/home/wags/.wine/drive_c/Program Files (x86)/ScanSoft/RealSpeakSolov4/speech/components/data/us_tom_full.dat"
HDR = 0x90
N_OFF = 0x6ed674
BODY = 60_504_808
REC = 10


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--show", type=int, default=6)
    a = ap.parse_args()

    b = Path(USELD).read_bytes()
    n = struct.unpack_from("<I", b, HDR + N_OFF)[0]
    t10 = HDR + N_OFF + 4
    arr = np.frombuffer(b[t10:t10 + n * REC], np.uint8).reshape(-1, REC)
    print(f"{n:,} units, {REC}-byte record at 0x{t10:x}\n")

    print(f"  {'lane':>5s}{'distinct':>10s}{'min':>6s}{'max':>6s}{'mean':>9s}")
    for k in range(REC):
        c = arr[:, k]
        print(f"  {k:>5d}{len(np.unique(c)):>10d}{int(c.min()):>6d}"
              f"{int(c.max()):>6d}{c.mean():>9.1f}")

    print("\n  multi-byte readings at every aligned start:")
    print(f"  {'lanes':>9s}{'width':>7s}{'distinct':>10s}{'max':>14s}"
          f"{'monotone':>10s}{'body/max':>10s}")
    cands = []
    for w, nm in ((2, "u16"), (3, "u24"), (4, "u32")):
        for k in range(REC - w + 1):
            v = np.zeros(len(arr), np.int64)
            for j in range(w):
                v |= arr[:, k + j].astype(np.int64) << (8 * j)
            mono = bool(np.all(np.diff(v) >= 0))
            mx = int(v.max())
            ratio = BODY / mx if mx else 0.0
            print(f"  {f'{k}..{k+w-1}':>9s}{nm:>7s}{len(np.unique(v)):>10d}"
                  f"{mx:>14,}{str(mono):>10s}{ratio:>10.3f}")
            if mono and mx > 1000:
                cands.append((k, w, nm, v, ratio))

    print("\n" + "=" * 78)
    print("MONOTONE candidates — an inventory offset must not go backwards")
    if not cands:
        print("  NONE. No aligned field in the 10-byte record is monotone, so")
        print("  the unit->codsb map is not a plain ascending offset here.")
        print("  Next: read the voice-font DLL's vtable[+0x34] handler, the")
        print("  function FUN_10005b60 actually calls.")
    for k, w, nm, v, ratio in cands:
        d = np.diff(v)
        nz = d[d > 0]
        print(f"\n  lanes {k}..{k+w-1} ({nm}): max {int(v.max()):,}  "
              f"body/max = {ratio:.4f}")
        print(f"    steps: {len(nz):,} positive, min {int(nz.min())} "
              f"median {int(np.median(nz))} max {int(nz.max())}")
        for f in (28, 37, 49):
            print(f"      as frame index, *{f} = {int(v.max())*f:,} "
                  f"vs body {BODY:,}  ({int(v.max())*f/BODY:.3f})")
            print(f"      steps divisible by {f}: "
                  f"{100*float((nz % f == 0).mean()):.2f}% "
                  f"(chance {100.0/f:.2f}%)")

    print("\n" + "=" * 78)
    print(f"first {a.show} records, raw bytes:")
    for i in range(a.show):
        print(f"  {i}: " + " ".join(f"{x:3d}" for x in arr[i]))
    print(f"last {a.show} records:")
    for i in range(n - a.show, n):
        print(f"  {i}: " + " ".join(f"{x:3d}" for x in arr[i]))

    out = {"n": int(n), "lane_distinct": [int(len(np.unique(arr[:, k])))
                                          for k in range(REC)],
           "monotone_fields": [[k, w] for k, w, _n, _v, _r in cands]}
    p = DATA / "useld_rec10.json"
    p.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(f"\nwrote {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
