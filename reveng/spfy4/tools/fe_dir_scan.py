"""Scan the FE .data section for MORE directories with the blob's signature.

fe_phoneme_blob.bin turned out to be a table directory: 30-byte records of
  +0  u8[8]  zero in the file (relocated pointers)
  +8  u8     flag (0x01 for every one of the 553)
  +9  u32    count
  +13 u32    size
  +17 u32    pointer (file offset into .data; VA = +0x08399000)
  +21 u8[9]  zero
and its 553 entries tile 0x000000..0x0314b5 with 100% exact abutment.

Registry A also has exactly 553 tables but lives at 0x0e2b58+, outside that
region -- so a SIBLING directory probably exists. This finds every run of
records matching the signature anywhere in .data, then reports which ones
tile cleanly (the tiling test is what separates a real directory from a
coincidental byte pattern).

    /home/wags/.venvs/speechify/bin/python fe_dir_scan.py
"""
import argparse
import struct
import sys
from pathlib import Path

ROOT = Path(r"/home/wags/Documents/Speechify")
DATA = ROOT / "spfy" / "data" / "fe_data_section.bin"
VA_BASE = 0x08399000
STRIDE = 30
MIN_RUN = 8


def is_rec(dat, o, n):
    """Does a 30-byte record at o look like a directory entry?"""
    if o + STRIDE > n:
        return None
    if dat[o:o + 8] != b"\0" * 8 or dat[o + 21:o + 30] != b"\0" * 9:
        return None
    flag = dat[o + 8]
    cnt, size, ptr = struct.unpack_from("<III", dat, o + 9)
    if size == 0 or size > 0x20000 or cnt == 0 or cnt > 0x20000:
        return None
    if ptr >= n or ptr + size > n:
        return None
    return (flag, cnt, size, ptr)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-run", type=int, default=MIN_RUN)
    args = ap.parse_args()

    dat = DATA.read_bytes()
    n = len(dat)
    print(f".data: {n} bytes (VA 0x{VA_BASE:08x}..0x{VA_BASE+n:08x})\n")

    runs = []
    o = 0
    while o + STRIDE <= n:
        r = is_rec(dat, o, n)
        if r is None:
            o += 1
            continue
        run = [r]
        p = o + STRIDE
        while True:
            q = is_rec(dat, p, n)
            if q is None:
                break
            run.append(q)
            p += STRIDE
        if len(run) >= args.min_run:
            runs.append((o, run))
            o = p
        else:
            o += 1

    print(f"candidate directory runs (>= {args.min_run} records): {len(runs)}\n")
    print(f"{'at':>8s} {'recs':>5s} {'flags':>16s} {'abut%':>7s} "
          f"{'region':>21s} {'bytes':>8s}")
    print("-" * 78)
    keep = []
    for at, run in runs:
        srt = sorted(run, key=lambda r: r[3])
        ab = sum(1 for a, b in zip(srt, srt[1:]) if b[3] == a[3] + a[2])
        pct = 100.0 * ab / max(1, len(srt) - 1)
        lo = srt[0][3]
        hi = srt[-1][3] + srt[-1][2]
        fl = sorted({r[0] for r in run})
        fs = ",".join(hex(f) for f in fl[:4]) + ("..." if len(fl) > 4 else "")
        print(f"{at:8d} {len(run):5d} {fs:>16s} {pct:6.1f}% "
              f"0x{lo:06x}..0x{hi:06x} {hi-lo:8d}")
        if pct > 90.0:
            keep.append((at, run, lo, hi))

    print(f"\ncleanly-tiling directories: {len(keep)}")
    for at, run, lo, hi in keep:
        cov = sum(r[2] for r in run)
        print(f"  at 0x{at:06x} (VA 0x{at+VA_BASE:08x}): {len(run)} tables, "
              f"region 0x{lo:06x}..0x{hi:06x}, "
              f"coverage {100.0*cov/max(1,hi-lo):.1f}%")
    return 0


if __name__ == "__main__":
    sys.exit(main())
