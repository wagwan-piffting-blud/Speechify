"""Carve the 553 tables the blob directory points at, with AUTHORITATIVE
boundaries, and decode them with the 469-entry symbol vocabulary.

fe_phoneme_blob.bin is not bytecode -- it is the FE's table directory:
  +0  u8[8]  zero on disk (pointers relocated at load)
  +8  u8     flag  (0x01 for all 553)
  +9  u32    count (number of logical entries)
  +13 u32    size  (bytes)
  +17 u32    ptr   (file offset into .data; VA = ptr + 0x08399000)
  +21 u8[9]  zero
Its 553 entries tile 0x000000..0x0314b5 with 552/552 exact abutments and
100.0% coverage -- that tiling is the proof the field reading is right.

These boundaries are authoritative in a way the earlier heuristic carves
(fe_tables_a/, fe_tables/) are not: both of those sit outside this region
entirely, so this is 201,909 bytes of previously uncarved data.

    /home/wags/.venvs/speechify/bin/python fe_blob_carve.py
"""
import argparse
import csv
import hashlib
import json
import struct
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(r"/home/wags/Documents/Speechify")
BLOB = ROOT / "spfy" / "data" / "fe_phoneme_blob.bin"
DATA = ROOT / "spfy" / "data" / "fe_data_section.bin"
VOCAB = ROOT / "spfy" / "build" / "fe_symbol_table.json"
OUT = ROOT / "spfy" / "data" / "fe_tables_dir"
TXT = ROOT / "reveng" / "spfy4" / "fe_dir_tables.txt"
N_DIR, STRIDE, VA_BASE = 553, 30, 0x08399000


def load_vocab():
    out = {}
    for e in json.loads(VOCAB.read_text(encoding="utf-8")):
        out[e["idx"]] = e["name"] if e["name"] else None
    return out


def dec(rec, vocab):
    parts = []
    for b in rec:
        n = vocab.get(b)
        parts.append(n if n and len(n) <= 2 else "{%02x}" % b)
    return "".join(parts)


def read_dir():
    raw = BLOB.read_bytes()
    out = []
    for i in range(N_DIR):
        r = raw[i * STRIDE:(i + 1) * STRIDE]
        out.append({"idx": i, "flag": r[8],
                    "count": struct.unpack_from("<I", r, 9)[0],
                    "size": struct.unpack_from("<I", r, 13)[0],
                    "ptr": struct.unpack_from("<I", r, 17)[0]})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-write", action="store_true")
    args = ap.parse_args()

    dat = DATA.read_bytes()
    vocab = load_vocab()
    dirs = read_dir()

    lo = min(d["ptr"] for d in dirs)
    hi = max(d["ptr"] + d["size"] for d in dirs)
    print(f"{N_DIR} tables, region 0x{lo:06x}..0x{hi:06x} "
          f"(VA 0x{lo+VA_BASE:08x}..0x{hi+VA_BASE:08x}), {hi-lo} bytes")
    print(f"sum of counts (logical entries): "
          f"{sum(d['count'] for d in dirs)}")

    if not args.no_write:
        OUT.mkdir(parents=True, exist_ok=True)

    rows = []
    alpha = Counter()
    with open(TXT, "w", encoding="utf-8") as f:
        f.write("FE table directory -- carved from fe_phoneme_blob.bin\n")
        f.write(f"{N_DIR} tables tiling .data 0x{lo:06x}..0x{hi:06x} "
                f"(VA 0x{lo+VA_BASE:08x}), {hi-lo} bytes, 100% abutment\n")
        f.write("Symbols decoded with the 469-entry FE vocabulary; "
                "{xx} = unmapped byte, | = NUL.\n\n")
        for d in dirs:
            blk = dat[d["ptr"]:d["ptr"] + d["size"]]
            h = hashlib.sha1(blk).hexdigest()[:12]
            rows.append({"idx": d["idx"], "flag": d["flag"],
                         "count": d["count"], "size": d["size"],
                         "data_off_hex": f"0x{d['ptr']:06x}",
                         "va_hex": f"0x{d['ptr']+VA_BASE:08x}",
                         "sha1_short": h})
            if not args.no_write:
                (OUT / f"d{d['idx']:03d}.bin").write_bytes(blk)
            for b in blk:
                alpha[b] += 1
            recs = [r for r in blk.split(b"\0") if r]
            f.write(f"--- d{d['idx']:03d}  count {d['count']}  "
                    f"size {d['size']}  off 0x{d['ptr']:06x}  "
                    f"VA 0x{d['ptr']+VA_BASE:08x}  nul-recs {len(recs)}\n")
            for r in recs:
                f.write("    " + dec(r, vocab) + "\n")

    if not args.no_write:
        with open(OUT / "manifest.csv", "w", newline="",
                  encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
        print(f"\nwrote {N_DIR} tables -> {OUT}")
    print(f"wrote decoded dump -> {TXT}")

    mapped = sum(c for b, c in alpha.items() if vocab.get(b))
    total = sum(alpha.values())
    print(f"\nbytes decoding to a known symbol: {mapped}/{total} "
          f"({100.0*mapped/total:.1f}%)")
    unk = [(b, c) for b, c in alpha.most_common() if not vocab.get(b)]
    print(f"distinct unmapped byte values: {len(unk)}  "
          f"top: {[(hex(b), c) for b, c in unk[:10]]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
