"""Map `synth_155mrf22.dll`'s .rdata: the offset directory and the codebooks.

`synth_codec_params.py` found .rdata splits into three regions that behave
differently across the three rate siblings:

    0x11000 .. 0x11100    256 B    differs   <- reads as u32 offsets ~0x179xx
    0x11100 .. 0x12000   3840 B    IDENTICAL <- shared constants
    0x12000 .. 0x17c00  23552 B    differs   <- the rate-specific tables

and the 22 vs 16 kHz difference in those u32s (660) tracks the difference in
.rdata virtual size (656). That is the signature of a DIRECTORY of offsets into
variable-size sub-tables, which is what a VQ codebook set looks like.

This tool tests that reading instead of assuming it: are the u32s in range, are
they ordered, do the implied table sizes repeat across siblings, and does the
identical middle region really hold no rate-specific data?
"""
import argparse
import sys
from pathlib import Path

import numpy as np

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import pefile                                               # noqa: E402

RS4 = Path(r"/home/wags/.wine/drive_c/Program Files (x86)/ScanSoft/RealSpeakSolov4/speech/components/synthesizer")
SIB = ["155mrf22", "112mrf16", "83swf11"]


def rdata(name):
    pe = pefile.PE(str(RS4 / f"synth_{name}.dll"), fast_load=True)
    out = None
    for s in pe.sections:
        if s.Name.rstrip(b"\x00") == b".rdata":
            out = (s.VirtualAddress, s.Misc_VirtualSize, s.get_data())
    pe.close()
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir-bytes", type=lambda s: int(s, 0), default=0x400,
                    help="how far to scan for directory entries")
    a = ap.parse_args()

    for name in SIB:
        rva, vsz, d = rdata(name)
        print("=" * 78)
        print(f"[{name}]  .rdata RVA 0x{rva:x}  vsize {vsz:,}  raw {len(d):,}")

        n = a.dir_bytes // 4
        u = np.frombuffer(d[:n * 4], "<u4").astype(np.int64)
        # A directory entry must point INSIDE .rdata (as an RVA) or be null.
        inside = ((u >= rva) & (u < rva + vsz)) | (u == 0)
        k = 0
        while k < len(inside) and inside[k]:
            k += 1
        print(f"  {k} leading u32 in-range-or-null (scanned {len(u)})")
        if k == 0:
            print("  -> NOT a directory of RVAs; first u32 = "
                  f"0x{int(u[0]):08x}")
            continue

        ent = u[:k]
        nz = ent[ent > 0]
        print(f"  {len(nz)} non-null, range 0x{int(nz.min()):x}..0x{int(nz.max()):x}"
              f"  (.rdata ends 0x{rva+vsz:x})")
        print(f"  sorted ascending: {bool(np.all(np.diff(nz) >= 0))}")
        srt = np.sort(np.unique(nz))
        sizes = np.diff(np.append(srt, rva + vsz))
        print(f"  {len(srt)} distinct targets; implied sizes "
              f"min {int(sizes.min())} max {int(sizes.max())} "
              f"sum {int(sizes.sum()):,}")
        print("  first 16 entries: " +
              " ".join(f"0x{int(x):05x}" for x in ent[:16]))
        print("  implied sizes   : " +
              " ".join(f"{int(x):5d}" for x in sizes[:16]))

        # What do the pointed-to tables look like as int16?
        for t in srt[:3]:
            off = int(t) - rva
            v = np.frombuffer(d[off:off + 32], "<i2")
            print(f"    @0x{int(t):05x}: i16 " +
                  " ".join(f"{x:6d}" for x in v[:12]))

    print("\n" + "=" * 78)
    print("SHARED MIDDLE REGION 0x11100..0x12000 (identical in all three)")
    rva, vsz, d = rdata("155mrf22")
    seg = d[0x11100 - rva:0x12000 - rva]
    v16 = np.frombuffer(seg, "<i2")
    v32 = np.frombuffer(seg, "<f4")
    print(f"  {len(seg)} B   i16 range [{v16.min()}, {v16.max()}]   "
          f"nonzero {int((v16 != 0).sum())}")
    print("  first 24 i16: " + " ".join(f"{x:6d}" for x in v16[:24]))
    print("  first 12 f32: " + " ".join(f"{x:.6g}" for x in v32[:12]))
    mono = np.all(np.diff(v16.astype(np.int64)) <= 0)
    print(f"  monotone non-increasing as i16: {bool(mono)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
