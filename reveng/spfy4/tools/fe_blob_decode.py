"""Decode what the blob's 553 directory entries actually point AT.

fe_blob_resolve.py showed the pointers do not hit registry A or B at all --
they address a different, scattered region of .data (file offsets ~0x005000
to ~0x025000, i.e. VA ~0x0839e000 to ~0x083be000). So these are 553 tables
nobody has carved yet.

This decodes each pointed-to block with the 469-entry symbol vocabulary and
checks the 'count' field against the number of NUL-terminated records found.
That check can FAIL: if count != records, the record layout is wrong.

    /home/wags/.venvs/speechify/bin/python fe_blob_decode.py --dump 30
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
VOCAB = ROOT / "spfy" / "build" / "fe_symbol_table.json"
N_DIR = 553
STRIDE = 30
VA_BASE = 0x08399000


def load_vocab():
    out = {}
    for e in json.loads(VOCAB.read_text(encoding="utf-8")):
        out[e["idx"]] = e["name"] if e["name"] else f"<{e['idx']}>"
    return out


def dec(rec, vocab):
    parts = []
    for b in rec:
        n = vocab.get(b)
        parts.append(n if n and len(n) <= 4 else f"<{b:02x}>")
    return "".join(p if len(p) == 1 else f"[{p}]" for p in parts)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dump", type=int, default=30)
    ap.add_argument("--recs", type=int, default=6,
                    help="records to show per table")
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args()

    raw = BLOB.read_bytes()
    dat = DATA.read_bytes()
    vocab = load_vocab()

    dirs = []
    for i in range(N_DIR):
        r = raw[i * STRIDE:(i + 1) * STRIDE]
        dirs.append((i, r[8],
                     struct.unpack_from("<I", r, 9)[0],
                     struct.unpack_from("<I", r, 13)[0],
                     struct.unpack_from("<I", r, 17)[0]))

    ok = bad = 0
    lines = []
    for i, flag, cnt, size, ptr in dirs:
        if size == 0 or ptr + size > len(dat):
            bad += 1
            continue
        blk = dat[ptr:ptr + size]
        recs, cur = [], []
        for b in blk:
            if b == 0:
                recs.append(cur)
                cur = []
            else:
                cur.append(b)
        if cur:
            recs.append(cur)
        # trailing NUL produces one empty tail record
        nrec = len([r for r in recs if r])
        if nrec == cnt:
            ok += 1
        else:
            bad += 1
        lines.append((i, flag, cnt, size, ptr, nrec,
                      [dec(r, vocab) for r in recs if r]))

    print(f"blocks where NUL-record count == directory 'count': "
          f"{ok}/{len(lines)} ({100.0*ok/max(1,len(lines)):.1f}%)")
    print(f"mismatched/unresolvable: {bad}\n")

    deltas = Counter(n - c for _i, _f, c, _s, _p, n, _r in lines)
    print(f"(nrec - count) histogram: {deltas.most_common(8)}\n")

    for i, flag, cnt, size, ptr, nrec, txt in lines[:args.dump]:
        va = ptr + VA_BASE
        print(f"--- dir[{i:3d}] flag 0x{flag:02x} count {cnt} size {size} "
              f"ptr 0x{ptr:06x} (VA 0x{va:08x}) recs {nrec}")
        for t in txt[:args.recs]:
            print(f"      {t}")
        if len(txt) > args.recs:
            print(f"      ... +{len(txt)-args.recs} more")

    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            for i, flag, cnt, size, ptr, nrec, txt in lines:
                f.write(f"--- dir[{i:3d}] flag 0x{flag:02x} count {cnt} "
                        f"size {size} ptr 0x{ptr:06x} "
                        f"(VA 0x{ptr+VA_BASE:08x}) recs {nrec}\n")
                for t in txt:
                    f.write(f"      {t}\n")
        print(f"\nwrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
