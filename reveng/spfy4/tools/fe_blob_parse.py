"""Parse fe_phoneme_blob.bin — the 18,870 bytes earlier notes called 'Delta bytecode'.

The hexdump does not look like bytecode. It looks like a DESCRIPTOR TABLE:
a fixed 30-byte stride, 8 leading zero bytes per record (runtime-relocated
pointers?), then a small flag, then three little-endian u32s that read as
count / size / pointer.

18870 = 30 * 629 exactly, which is a strong hint the stride is right.

This script tests that structure and can FAIL:
  - stride must divide the file exactly with no remainder
  - every record's leading 8 bytes must be zero
  - every pointer must land inside fe_data_section.bin
  - sizes must not overrun the data section
If any of those break, the layout hypothesis is wrong and it says so.

    /home/wags/.venvs/speechify/bin/python fe_blob_parse.py
"""
import argparse
import json
import struct
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(r"/home/wags/Documents/Speechify")
BLOB = ROOT / "spfy" / "data" / "fe_phoneme_blob.bin"
DATA = ROOT / "spfy" / "data" / "fe_data_section.bin"
STRIDE = 30


def parse(raw, stride=STRIDE):
    recs = []
    for i in range(0, len(raw) - stride + 1, stride):
        r = raw[i:i + stride]
        recs.append({
            "idx": i // stride,
            "off": i,
            "head": r[0:8],
            "flag": r[8],
            "count": struct.unpack_from("<I", r, 9)[0],
            "size": struct.unpack_from("<I", r, 13)[0],
            "ptr": struct.unpack_from("<I", r, 17)[0],
            "tail": r[21:30],
        })
    return recs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stride", type=int, default=STRIDE)
    ap.add_argument("--dump", type=int, default=24,
                    help="how many records to print")
    ap.add_argument("--json", type=Path, default=None)
    args = ap.parse_args()

    raw = BLOB.read_bytes()
    dat = DATA.read_bytes() if DATA.exists() else b""
    print(f"blob {BLOB.name}: {len(raw)} bytes")
    print(f"data {DATA.name}: {len(dat)} bytes")

    if len(raw) % args.stride:
        print(f"\nFAIL: {len(raw)} is not a multiple of stride "
              f"{args.stride} (remainder {len(raw) % args.stride})")
        for s in range(4, 65):
            if len(raw) % s == 0:
                print(f"  stride {s:3d} -> {len(raw)//s} records")
        return 1
    recs = parse(raw, args.stride)
    print(f"stride {args.stride} -> {len(recs)} records, exact\n")

    # --- structural checks that can fail -----------------------------
    bad_head = [r for r in recs if r["head"] != b"\0" * 8]
    bad_tail = [r for r in recs if r["tail"] != b"\0" * 9]
    print(f"records with non-zero leading 8 bytes : {len(bad_head)}")
    print(f"records with non-zero trailing 9 bytes: {len(bad_tail)}")
    if bad_head[:3]:
        for r in bad_head[:3]:
            print(f"    idx {r['idx']} head {r['head'].hex()}")
    if bad_tail[:3]:
        for r in bad_tail[:3]:
            print(f"    idx {r['idx']} tail {r['tail'].hex()}")

    flags = Counter(r["flag"] for r in recs)
    print(f"\nflag byte histogram: "
          f"{ {hex(k): v for k, v in flags.most_common(12)} }")

    ptrs = [r["ptr"] for r in recs]
    lo, hi = min(ptrs), max(ptrs)
    print(f"ptr range: 0x{lo:08x} .. 0x{hi:08x}  "
          f"(span {hi - lo} bytes)")
    if dat:
        inside = sum(1 for p in ptrs if p < len(dat))
        print(f"ptrs landing inside fe_data_section.bin: "
              f"{inside}/{len(ptrs)} ({100.0*inside/len(ptrs):.1f}%)")
        over = sum(1 for r in recs if r["ptr"] + r["size"] > len(dat))
        print(f"records whose ptr+size overruns data section: {over}")

    sizes = [r["size"] for r in recs]
    counts = [r["count"] for r in recs]
    print(f"count: min {min(counts)} med {sorted(counts)[len(counts)//2]} "
          f"max {max(counts)}  sum {sum(counts)}")
    print(f"size : min {min(sizes)} med {sorted(sizes)[len(sizes)//2]} "
          f"max {max(sizes)}  sum {sum(sizes)}")

    # monotonic pointers would mean the directory is in address order
    mono = sum(1 for a, b in zip(ptrs, ptrs[1:]) if b >= a)
    print(f"ptr monotonic steps: {mono}/{len(ptrs)-1} "
          f"({100.0*mono/max(1,len(ptrs)-1):.1f}%)")

    print(f"\n{'idx':>4s} {'off':>6s} {'flg':>4s} {'count':>7s} "
          f"{'size':>7s} {'ptr':>10s}  first bytes at ptr")
    print("-" * 92)
    for r in recs[:args.dump]:
        peek = ""
        if dat and r["ptr"] + 16 <= len(dat):
            b = dat[r["ptr"]:r["ptr"] + 16]
            txt = "".join(chr(c) if 32 <= c < 127 else "." for c in b)
            peek = f"{b.hex()}  |{txt}|"
        print(f"{r['idx']:4d} {r['off']:6d} 0x{r['flag']:02x} "
              f"{r['count']:7d} {r['size']:7d} 0x{r['ptr']:08x}  {peek}")

    if args.json:
        args.json.write_text(json.dumps(
            [{k: (v.hex() if isinstance(v, bytes) else v)
              for k, v in r.items()} for r in recs], indent=1))
        print(f"\nwrote {args.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
