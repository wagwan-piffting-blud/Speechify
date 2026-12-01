"""Dump `synth_155mrf22.dll`'s interface vtable and the code region Ghidra missed.

`synth_GetInterface` (0x10002b60) returns `DAT_100110c8`. `synth_rdata_map.py`
showed .rdata opens with 41 in-range pointers (the string table) and then stops
being pointer-like -- because at 0x110c8 the values become CODE addresses, which
are not inside .rdata. That boundary is the vtable.

Ghidra creates no function at 0x10005f42 even though the sibling diff puts 19
rate-dependent constants in 0x10005ed0..0x100060f0: nothing CALLs it directly,
it is only ever reached through this vtable, so there is no xref to seed
auto-analysis. Printing the vtable gives the entry points to disassemble.

Also disassembles the missed region with capstone so the constants can be read
in context without waiting on Ghidra.
"""
import argparse
import sys
from pathlib import Path

import numpy as np

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import capstone                                              # noqa: E402
import pefile                                                # noqa: E402

DLL = Path(r"/home/wags/.wine/drive_c/Program Files (x86)/ScanSoft/RealSpeakSolov4/speech/components/synthesizer/synth_155mrf22.dll")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dll", default=str(DLL))
    ap.add_argument("--vtable", type=lambda s: int(s, 0), default=0x100110c8)
    ap.add_argument("--entries", type=int, default=20)
    ap.add_argument("--dis-from", type=lambda s: int(s, 0), default=0x10005ed0)
    ap.add_argument("--dis-to", type=lambda s: int(s, 0), default=0x100060f0)
    a = ap.parse_args()

    pe = pefile.PE(a.dll)
    base = pe.OPTIONAL_HEADER.ImageBase
    lo = min(s.VirtualAddress for s in pe.sections) + base
    hi = max(s.VirtualAddress + s.Misc_VirtualSize for s in pe.sections) + base

    def read(va, n):
        return pe.get_data(va - base, n)

    print(f"image 0x{base:x}  sections 0x{lo:x}..0x{hi:x}")
    print(f"\nVTABLE at 0x{a.vtable:x}")
    raw = read(a.vtable, a.entries * 4)
    vals = np.frombuffer(raw, "<u4")
    text = [s for s in pe.sections if s.Name.rstrip(b"\x00") == b".text"][0]
    tlo, thi = text.VirtualAddress + base, text.VirtualAddress + base + text.Misc_VirtualSize
    fns = []
    for i, v in enumerate(vals):
        v = int(v)
        if tlo <= v < thi:
            kind = "CODE"
            fns.append(v)
        elif lo <= v < hi:
            kind = "data"
        else:
            f = np.frombuffer(raw[i * 4:i * 4 + 4], "<f4")[0]
            kind = f"float {f:.6g}" if abs(f) < 1e6 else "?"
        print(f"  [{i:2d}] +0x{i*4:02x}  0x{v:08x}   {kind}")

    print(f"\n{len(fns)} code pointers -> disassemble each as an interface entry")

    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
    md.detail = False
    code = read(a.dis_from, a.dis_to - a.dis_from)
    print(f"\nMISSED REGION 0x{a.dis_from:x}..0x{a.dis_to:x} "
          f"({a.dis_to - a.dis_from} B)")
    for ins in md.disasm(code, a.dis_from):
        print(f"  0x{ins.address:08x}  {ins.mnemonic:<7s} {ins.op_str}")
    pe.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
