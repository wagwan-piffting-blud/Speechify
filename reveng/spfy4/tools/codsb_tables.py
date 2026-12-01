"""Extract every codec table into C, and test the LSF-codebook hypothesis.

Tables located in synth_155mrf22.dll's rate-specific .rdata region by RE:

    0x1001202c   LSP interpolation weights, one per subframe (DAT_1001202c)
    0x10012034   bit-allocation tables, 3 x 0x70
    0x10012244   8192-entry COSINE table (FUN_1000f480: lsf*0x4000/0x6488>>1,
                 clamped to 0x1fff, then indexed -- that is where the `8191`
                 mask from the very first scan comes from)
    0x10016244   4 int16 MA gain-predictor coefficients (FUN_1000fa60)
    0x1001654c   LOG table, 1024 entries  (FUN_1000de90, index v>>5 & 0x3ff)
    0x10016d4c   EXP table              (FUN_1000dee0, index v>>5 & 0x7ff)
    0x1001754c   pitch-gain table       (FUN_1000e190, idx8 * 2)

## The LSF codebook

`FUN_1000f9a0` reads it through `param_5[0x17b]`, a runtime pointer, so it is
not a fixed address in the DLL. The `codsb` container carries a TOC of
41176 - 144 = **41,032 bytes** that `FUN_10005d50` maps separately and copies to
the heap, which is exactly the shape of a per-voice table.

    5 stages x 256 entries x 16 coefficients x 2 bytes = 40,960
    41,032 - 40,960 = 72 bytes of slack

⚠ That is a HYPOTHESIS, and a 72-byte residual is not proof -- many layouts land
within 72 bytes of 41,032. It is tested here on content, not arithmetic: an LSF
codebook is a set of small signed corrections, so as int16 it must be
narrow-range, near-zero-mean, and NOT uniformly distributed. Random or
mismatched data fails all three. The decisive test is still whether audio comes
out.
"""
import argparse
import sys
from pathlib import Path

import numpy as np

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import pefile                                               # noqa: E402

OUT = Path(__file__).resolve().parent.parent / "codsb"
SYN = Path(r"/home/wags/.wine/drive_c/Program Files (x86)/ScanSoft/RealSpeakSolov4/speech/components/synthesizer/synth_155mrf22.dll")
CODSB = Path(r"/home/wags/.wine/drive_c/Program Files (x86)/ScanSoft/RealSpeakSolov4/speech/components/data/vf_tom_full_155mrf22_270_06.dat")

TABLES = [
    ("COS",      0x10012244, 8192, "cosine, FUN_1000f480"),
    ("GAIN_MA",  0x10016244,    4, "4-tap MA gain predictor, FUN_1000fa60"),
    ("LOG",      0x1001654c, 1024, "log, FUN_1000de90"),
    ("EXP",      0x10016d4c, 2048, "exp, FUN_1000dee0"),
    ("PGAIN",    0x1001754c,  256, "pitch gain, indexed by the 8-bit field"),
    ("LSP_INTERP", 0x1001202c,  4, "per-subframe interpolation weight"),
    ("FGAIN",    0x10017750,   64, "fixed-codebook gain, 6-bit idx, FUN_1000fbf0"),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--toc-hdr", type=int, default=72,
                    help="bytes of TOC preceding the codebook")
    a = ap.parse_args()

    pe = pefile.PE(str(SYN))
    base = pe.OPTIONAL_HEADER.ImageBase

    def rd(va, n):
        return pe.get_data(va - base, n * 2)

    print("=" * 78)
    print("DLL TABLES")
    blobs = {}
    for name, va, n, note in TABLES:
        v = np.frombuffer(rd(va, n), "<i2")
        blobs[name] = v
        print(f"  {name:<12s} 0x{va:x}  {n:>5d} x i16  "
              f"[{v.min():>7d},{v.max():>7d}]  {note}")
        if name == "COS":
            print(f"      head: {' '.join(str(int(x)) for x in v[:6])}  "
                  f"tail: {' '.join(str(int(x)) for x in v[-4:])}")
    pe.close()

    print("\n" + "=" * 78)
    print("LSF CODEBOOK HYPOTHESIS — the codsb TOC")
    raw = CODSB.read_bytes()
    toc = raw[0x90:41176]
    print(f"  TOC {len(toc):,} B at 0x90..41176")
    need = 5 * 256 * 16 * 2
    print(f"  5 x 256 x 16 x i16 = {need:,} B   slack {len(toc)-need} B")

    cb = np.frombuffer(toc[a.toc_hdr:a.toc_hdr + need], "<i2")
    if len(cb) < need // 2:
        print("  TOC too small under this offset")
        return 1
    cb = cb.reshape(5, 256, 16)
    print(f"\n  {'stage':>6s}{'min':>8s}{'max':>8s}{'mean':>9s}{'sd':>9s}"
          f"{'|v|<2048':>10s}")
    ok = True
    for s in range(5):
        v = cb[s].astype(np.float64)
        frac = float((np.abs(v) < 2048).mean())
        print(f"  {s:>6d}{int(v.min()):>8d}{int(v.max()):>8d}"
              f"{v.mean():>9.1f}{v.std():>9.1f}{100*frac:>9.1f}%")
        if frac < 0.5:
            ok = False

    flat = cb.reshape(-1).astype(np.float64)
    uni = np.abs(flat).max()
    hist = np.histogram(flat, bins=64)[0].astype(float)
    peak = hist.max() / max(hist.mean(), 1e-9)
    print(f"\n  overall mean {flat.mean():.1f}  sd {flat.std():.1f}  "
          f"max|v| {uni:.0f}  hist peak/mean {peak:.2f}")
    print("  (uniform/random data gives peak/mean ~1.0; a real codebook is "
          "peaked)")
    if ok and peak > 1.6:
        print("\n  >>> CONSISTENT with an LSF codebook. Audio is still the test.")
    else:
        print("\n  >>> NOT consistent -- the codebook is elsewhere, or the "
              "72-byte offset is wrong. Try --toc-hdr 0.")

    print("\n" + "=" * 78)
    hpath = OUT / "tables.h"
    cpath = OUT / "tables.c"
    with open(hpath, "w", encoding="utf-8") as f:
        f.write("/* tables.h -- generated by tools/codsb_tables.py. "
                "Do not edit. */\n#ifndef CODSB_TABLES_H\n"
                "#define CODSB_TABLES_H\n\n#include <stdint.h>\n\n")
        for name, _va, n, note in TABLES:
            f.write(f"/* {note} */\nextern const int16_t CODSB_{name}[{n}];\n\n")
        f.write("#endif\n")
    with open(cpath, "w", encoding="utf-8") as f:
        f.write("/* tables.c -- generated by tools/codsb_tables.py. "
                "Do not edit.\n * Extracted verbatim from "
                "synth_155mrf22.dll (byte-identical in both installs). */\n"
                '#include "tables.h"\n\n')
        for name, _va, n, _note in TABLES:
            v = blobs[name]
            f.write(f"const int16_t CODSB_{name}[{n}] = {{\n")
            for i in range(0, len(v), 12):
                f.write("    " + ", ".join(str(int(x)) for x in v[i:i + 12])
                        + ",\n")
            f.write("};\n\n")
    print(f"wrote {hpath}\nwrote {cpath}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
