"""Extract the `codsb` frame BIT-ALLOCATION table from the synth DLLs.

`FUN_1000ec90` is the entire bitstream reader and it is table driven:

    explode `nbytes` of the coded frame into bits, LSB-FIRST within each byte
    for i in range(nfields):
        out[i] = take width[i] bits      # FUN_1000ed30
    width = (ushort *)(&DAT_10012034 + (lpc_order - 15) * 0x70)

0x70 = 112 B = 56 ushorts per variant, and `DAT_10012034` sits at the very front
of the rate-specific .rdata region (0x12000..0x1654c) found by
`synth_rdata_map.py`. So the frame layout is literally a table we can read out
rather than something to reverse.

**The check that makes this falsifiable:** the widths must sum to something that
FITS the frame, and for a fixed-size frame they should sum to very nearly
8*nbytes. `FUN_1000ec90` explodes into `local_188[392]`, so a frame is at most
392 bits = 49 bytes. A candidate variant whose widths sum outside [1, 392] is
not a bit-allocation table and the tool says so instead of printing numbers.

`FUN_1000e190` also fixes the frame geometry independently: 4 subframes of
0x50 = 80 samples = **320 samples per frame**, LPC order from `param_5[1]`
(16 in the 22 kHz build), 4-5 algebraic pulses, 1-3 codebook stages.
Per subframe the decoder consumes 5, 7 or 9 index slots, so for 4 subframes
expect roughly 4*5..4*9 = 20..36 fields plus the LSF fields.
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import pefile                                               # noqa: E402

DATA = Path(__file__).resolve().parent.parent / "data"
SYN = Path(r"/home/wags/.wine/drive_c/Program Files (x86)/ScanSoft/RealSpeakSolov4/speech/components/synthesizer")
SIB = {"155mrf22": 22050, "112mrf16": 16000, "83swf11": 11025}

TAB = 0x10012034        # DAT_10012034
STRIDE = 0x70           # bytes per lpc-order variant
MAXBITS = 392           # local_188[392] in FUN_1000ec90


def load(name):
    pe = pefile.PE(str(SYN / f"synth_{name}.dll"), fast_load=True)
    base = pe.OPTIONAL_HEADER.ImageBase
    out = {}
    for s in pe.sections:
        nm = s.Name.rstrip(b"\x00").decode("ascii", "replace")
        out[nm] = (s.VirtualAddress + base, s.get_data())
    pe.close()
    return out


def read(sec, va, n):
    for _nm, (lo, d) in sec.items():
        if lo <= va < lo + len(d):
            return d[va - lo:va - lo + n]
    return b""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--variants", type=int, default=6,
                    help="how many 0x70 blocks to try")
    a = ap.parse_args()
    out = {}

    for name, sr in SIB.items():
        sec = load(name)
        print("=" * 78)
        print(f"[{name}]  {sr} Hz   table 0x{TAB:x}, stride 0x{STRIDE:x}")
        rec = {}
        for v in range(a.variants):
            va = TAB + v * STRIDE
            raw = read(sec, va, STRIDE)
            if len(raw) < STRIDE:
                break
            w = np.frombuffer(raw, "<u2")
            # a width table is small positive ints; stop at the first 0 or >32
            nf = 0
            while nf < len(w) and 1 <= w[nf] <= 32:
                nf += 1
            tot = int(w[:nf].sum())
            order = 15 + v
            ok = 1 <= tot <= MAXBITS and nf >= 8
            flag = "  <== PLAUSIBLE" if ok else ""
            print(f"  order {order:2d} (block {v}) @0x{va:x}: "
                  f"{nf:2d} fields, {tot:4d} bits = {tot/8:6.2f} B{flag}")
            if nf:
                print(f"      widths: {' '.join(str(int(x)) for x in w[:nf])}")
            rec[order] = {"va": va, "nfields": nf, "bits": tot,
                          "widths": [int(x) for x in w[:nf]],
                          "plausible": bool(ok)}
        out[name] = rec

    print("\n" + "=" * 78)
    print("CROSS-CHECK")
    print("  A real bit-allocation table must satisfy ALL of:")
    print("    * every width in 1..32")
    print("    * total bits <= 392 (the size of local_188 in FUN_1000ec90)")
    print("    * field count consistent with 4 subframes x 5/7/9 slots + LSF")
    print("  If no block satisfies these, DAT_10012034 is not the table base")
    print("  and the offset must come from the code, not from this scan.")

    p = DATA / "codsb_bitalloc.json"
    p.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(f"\nwrote {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
