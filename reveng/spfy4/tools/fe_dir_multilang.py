"""Is the FE table-directory format universal across languages?

en-US's fe_phoneme_blob.bin turned out to be a 553-entry table directory
whose (ptr,size) pairs tile .data with 552/552 exact abutments
(reveng/spfy4/17_fe_blob_cracked.md). This runs the same structural test
against every SWIttsFe-*.dll we have.

Record signature, 30-byte stride:
  +0  u8[8]  zero on disk (relocated pointers)
  +8  u8     flag
  +9  u32    count
  +13 u32    size
  +17 u32    ptr    -- offset RELATIVE TO .data start, so language-portable
  +21 u8[9]  zero

Two things this settles:
  1. universality -- if every FE has exactly one cleanly-tiling directory,
     the format is confirmed independently 9 times over, not inferred once.
  2. which numbers are structural vs language data -- if table COUNT varies
     per language, the directory is generated per-voice, not shared.

It can fail: a language with zero tiling directories, or several, breaks the
"one directory per FE" reading.

    /home/wags/.venvs/speechify/bin/python fe_dir_multilang.py
"""
import argparse
import struct
import sys
from collections import Counter
from pathlib import Path

BIN = Path(r"/home/wags/Documents/Speechify/bin")
STRIDE = 30
MIN_RUN = 8


def pe_sections(buf):
    if buf[:2] != b"MZ":
        raise ValueError("not a PE")
    pe = struct.unpack_from("<I", buf, 0x3C)[0]
    if buf[pe:pe + 4] != b"PE\0\0":
        raise ValueError("no PE sig")
    coff = pe + 4
    _mach, nsec = struct.unpack_from("<HH", buf, coff)
    optsz = struct.unpack_from("<H", buf, coff + 16)[0]
    opt = coff + 20
    magic = struct.unpack_from("<H", buf, opt)[0]
    imgbase = (struct.unpack_from("<Q", buf, opt + 24)[0] if magic == 0x20b
               else struct.unpack_from("<I", buf, opt + 28)[0])
    out = []
    for i in range(nsec):
        s = opt + optsz + i * 40
        name = buf[s:s + 8].rstrip(b"\0").decode("ascii", "replace")
        vsz, va, rsz, ro = struct.unpack_from("<IIII", buf, s + 8)
        out.append({"name": name, "va": va, "vsize": vsz,
                    "raw_off": ro, "raw_size": rsz})
    return imgbase, out


def get_data(path):
    buf = path.read_bytes()
    imgbase, secs = pe_sections(buf)
    for s in secs:
        if s["name"] == ".data":
            blob = buf[s["raw_off"]:s["raw_off"] + s["raw_size"]]
            return blob, imgbase + s["va"], s["vsize"]
    return None, None, None


def is_rec(dat, o, n):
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


def scan(dat, min_run):
    n = len(dat)
    runs, o = [], 0
    while o + STRIDE <= n:
        r = is_rec(dat, o, n)
        if r is None:
            o += 1
            continue
        run, p = [r], o + STRIDE
        while True:
            q = is_rec(dat, p, n)
            if q is None:
                break
            run.append(q)
            p += STRIDE
        if len(run) >= min_run:
            runs.append((o, run))
            o = p
        else:
            o += 1
    return runs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-run", type=int, default=MIN_RUN)
    ap.add_argument("--glob", default="SWIttsFe-*.dll")
    args = ap.parse_args()

    dlls = sorted(BIN.glob(args.glob))
    if not dlls:
        print(f"no DLLs matching {args.glob} in {BIN}")
        return 1

    print(f"{'FE DLL':<24s} {'.data':>9s} {'dirs':>5s} {'tables':>7s} "
          f"{'abut%':>7s} {'region bytes':>13s} {'entries':>9s} {'dir@':>9s}")
    print("-" * 92)
    summary = []
    for d in dlls:
        try:
            dat, va, _vs = get_data(d)
        except ValueError as e:
            print(f"{d.name:<24s} {'-':>9s}  PE error: {e}")
            continue
        if dat is None:
            print(f"{d.name:<24s} {'-':>9s}  no .data section")
            continue
        runs = scan(dat, args.min_run)
        good = []
        for at, run in runs:
            srt = sorted(run, key=lambda r: r[3])
            ab = sum(1 for a, b in zip(srt, srt[1:]) if b[3] == a[3] + a[2])
            pct = 100.0 * ab / max(1, len(srt) - 1)
            if pct > 90.0:
                good.append((at, run, pct, srt))
        if not good:
            print(f"{d.name:<24s} {len(dat):9d} {0:5d} {'-':>7s} "
                  f"{'-':>7s} {'-':>13s} {'-':>9s}  NO TILING DIRECTORY")
            summary.append((d.name, 0, 0, 0, 0))
            continue
        for at, run, pct, srt in good:
            lo = srt[0][3]
            hi = srt[-1][3] + srt[-1][2]
            ent = sum(r[1] for r in run)
            print(f"{d.name:<24s} {len(dat):9d} {len(good):5d} "
                  f"{len(run):7d} {pct:6.1f}% {hi-lo:13d} {ent:9d} "
                  f"0x{at:07x}")
            summary.append((d.name, len(good), len(run), hi - lo, ent))

    print()
    n_ok = sum(1 for s in summary if s[1] == 1)
    print(f"FEs with EXACTLY ONE cleanly-tiling directory: "
          f"{n_ok}/{len(summary)}")
    tabs = Counter(s[2] for s in summary if s[1])
    print(f"table-count values seen: {dict(tabs)}")
    if len(tabs) > 1:
        print("  -> table count VARIES by language: the directory is "
              "generated per-voice, it is not a shared structure.")
    else:
        print("  -> identical table count everywhere: structural, not data.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
