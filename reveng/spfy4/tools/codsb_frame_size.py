"""Determine the `codsb` frame size from the `useld` unit offsets.

## Why the obvious tests failed

1. **Exact division does not pick a variant.** RS4 body = 60,504,808 B and
   60,504,808 = 7 * 8,643,544, so it divides exactly by BOTH 28 (order-15) and
   49 (order-17). Divisibility is not diagnostic.
2. **Field autocorrelation does not work either.** `codsb_unpack.py` unpacked
   400,000 frames at 28 B and every one of the 25 fields came back essentially
   uniform with lag-1 r ~ 0. That is NOT evidence against the layout -- a
   well-designed CELP bitstream is meant to look white, and LSF/gain VQ indices
   are codebook indices with no obligation to be temporally ordered. The test
   could not have discriminated and is discarded, not reinterpreted.

## The test that can discriminate

`FUN_10005b60` maps a unit's coded bytes as

    brk_DataMap(handle, hdrlen + offset, length, ...)

with `(offset, length)` handed over by the voice-font component. The RS4 `useld`
20-byte unit record carries a 24-bit value in lanes 0-2. If that value is a BYTE
offset into `codsb`, every unit must begin on a frame boundary, so **all offsets
are multiples of the frame size**. If it is a FRAME index instead, then
`max(offset) * framesize` must land just inside the body.

Both readings are tested for every candidate size, and a size only wins if it
beats the alternatives by a wide margin -- chance agreement is bounded, because
a random value is a multiple of F with probability 1/F.

⚠ 24 bits addresses 16.7 MB but the body is 60.5 MB, so a raw byte offset
CANNOT cover the file. That already argues for the frame-index reading, and the
numbers below decide it.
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
CODSB = r"/home/wags/.wine/drive_c/Program Files (x86)/ScanSoft/RealSpeakSolov4/speech/components/data/vf_tom_full_155mrf22_270_06.dat"
HDR = 0x90
N_OFF = 0x6ed674            # from FUN_100124f0
CODSB_HDR = 41176
FRAME_SAMPLES = 320
SR = 22050.0

# candidate frame sizes: the three bit-allocation variants, byte-aligned
CANDS = {15: 28, 16: 37, 17: 49}


def load_useld():
    b = Path(USELD).read_bytes()
    n = struct.unpack_from("<I", b, HDR + N_OFF)[0]
    t10 = HDR + N_OFF + 4
    t20 = t10 + ((n * 10 + 3) & ~3)
    a10 = np.frombuffer(b[t10:t10 + n * 10], np.uint8).reshape(-1, 10)
    a20 = np.frombuffer(b[t20:t20 + n * 20], np.uint8).reshape(-1, 20)
    return n, a10, a20


def u24(a, k=0):
    return (a[:, k].astype(np.int64) | (a[:, k + 1].astype(np.int64) << 8)
            | (a[:, k + 2].astype(np.int64) << 16))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-f", type=int, default=64)
    a = ap.parse_args()

    n, a10, a20 = load_useld()
    body = Path(CODSB).stat().st_size - CODSB_HDR
    print(f"useld: {n:,} units   codsb body: {body:,} B")

    o20 = u24(a20)
    o10 = u24(a10)
    for nm, o in (("20-byte rec lanes 0-2", o20), ("10-byte rec lanes 0-2", o10)):
        print(f"\n[{nm}]  min {o.min():,}  max {o.max():,}  "
              f"sorted {bool(np.all(np.diff(o) >= 0))}  "
              f"distinct {len(np.unique(o)):,}")
        print(f"   max * F for F in 28/37/49: " +
              "  ".join(f"{int(o.max())*f:,}" for f in (28, 37, 49)) +
              f"   (body {body:,})")

    print("\n" + "=" * 78)
    print("A. BYTE-OFFSET reading — what fraction of offsets divide by F?")
    print(f"  {'F':>4s}{'20-byte rec':>14s}{'10-byte rec':>14s}{'chance':>10s}")
    best = []
    for f in range(2, a.max_f + 1):
        p20 = float((o20 % f == 0).mean())
        p10 = float((o10 % f == 0).mean())
        ch = 1.0 / f
        if p20 > 4 * ch or p10 > 4 * ch:
            best.append((f, p20, p10))
        if f in CANDS.values():
            print(f"  {f:>4d}{100*p20:>13.2f}%{100*p10:>13.2f}%{100*ch:>9.2f}%"
                  f"   <== variant")
    print(f"\n  sizes beating chance by 4x: "
          f"{[(f, round(100*x,1), round(100*y,1)) for f, x, y in best][:12]}")

    print("\n" + "=" * 78)
    print("B. FRAME-INDEX reading — does max(index)*F fit the body?")
    print(f"  {'order':>6s}{'F':>4s}{'max*F':>16s}{'body':>16s}{'fit':>9s}")
    fits = {}
    for order, f in CANDS.items():
        need = int(o20.max()) * f
        frac = need / body
        tag = "INSIDE" if 0.80 <= frac <= 1.0 else ("over" if frac > 1 else "short")
        fits[order] = {"F": f, "need": need, "frac": frac, "tag": tag}
        print(f"  {order:>6d}{f:>4d}{need:>16,}{body:>16,}{frac:>8.3f}  {tag}")

    print("\n" + "=" * 78)
    print("C. Consistency of unit LENGTHS")
    d = np.diff(np.sort(np.unique(o20)))
    print(f"  consecutive distinct offsets: min {int(d.min())} "
          f"median {int(np.median(d))} max {int(d.max())}")
    for f in (28, 37, 49):
        print(f"    multiples of {f}: {100*float((d % f == 0).mean()):.2f}% "
              f"(chance {100.0/f:.2f}%)")

    print("\n" + "=" * 78)
    print("READ")
    print("  A byte-offset reading needs the offsets to be multiples of F AND")
    print("  24 bits to reach 60.5 MB -- it cannot, so a high divisibility rate")
    print("  there would mean the field is something else entirely.")
    print("  A frame-index reading needs max(index)*F just inside the body.")
    print("  Whichever is clean names the frame size; if neither is, the")
    print("  offsets live in the 10-byte record or in the voice-font DLL's")
    print("  own tables and must be read from FUN_100124f0's consumers.")

    out = {"units": int(n), "body": int(body),
           "o20": {"min": int(o20.min()), "max": int(o20.max())},
           "o10": {"min": int(o10.min()), "max": int(o10.max())},
           "frame_index_fit": fits}
    p = DATA / "codsb_frame_size.json"
    p.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(f"\nwrote {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
