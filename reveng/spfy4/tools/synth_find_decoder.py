"""Find the `codsb` frame decoder inside `synth_155mrf22.dll` without Ghidra.

Ghidra's auto-analysis creates no function at 0x10005f42 (or at five of the
twelve vtable entries): the DLL exports only `synth_GetInterface`, everything
else is reached through the returned vtable, so there is no call xref to seed
it. Rather than wait on that, walk the code here.

Recursive descent from the vtable entries, then score every discovered function
by what it TOUCHES:

    codebook refs   absolute addresses in 0x10012000..0x10017c00 -- the
                    rate-SPECIFIC .rdata region (`synth_rdata_map.py`)
    window refs     0x10011100..0x10012000 -- the shared overlap-add window
    rate consts     the 26 constants that step 160 B per rate sibling
                    (`synth_codec_params.py`)

A function that indexes the rate-specific tables in a loop IS the decoder. One
that touches only the shared window is the overlap-add stage. This ranks them
instead of guessing.

⚠ Recursive descent misses code reached only through computed jumps (jump
tables). Any gap between a discovered function's end and the next start is
reported as UNCLAIMED so that a miss is visible rather than silent.
"""
import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import capstone                                              # noqa: E402
import pefile                                                # noqa: E402

DATA = Path(__file__).resolve().parent.parent / "data"
DLL = Path(r"/home/wags/.wine/drive_c/Program Files (x86)/ScanSoft/RealSpeakSolov4/speech/components/synthesizer/synth_155mrf22.dll")

VTABLE = 0x100110c8
CODEBOOK = (0x10012000, 0x10017c00)
WINDOW = (0x10011100, 0x10012000)
STOP = {"ret", "retf", "jmp", "int3", "ud2"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", type=int, default=14)
    ap.add_argument("--dump", default="", help="hex address to disassemble")
    a = ap.parse_args()

    pe = pefile.PE(str(DLL))
    base = pe.OPTIONAL_HEADER.ImageBase
    text = [s for s in pe.sections if s.Name.rstrip(b"\x00") == b".text"][0]
    tlo = text.VirtualAddress + base
    thi = tlo + text.Misc_VirtualSize
    code = text.get_data()

    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
    md.detail = True

    def at(va, n=16):
        o = va - tlo
        return code[o:o + n]

    # The main vtable is not enough: the synth object holds THREE sub-component
    # (vtable, instance) pairs at +0x44/+0x5c/+0x74 whose code is only ever
    # called indirectly, which is why a descent from `VTABLE` alone claimed 28.8%
    # of .text. Every vtable lives in .rdata, so seed from EVERY aligned dword
    # anywhere in .rdata/.data that points into .text.
    seeds = set()
    for s in pe.sections:
        nm = s.Name.rstrip(b"\x00")
        if nm not in (b".rdata", b".data"):
            continue
        d = s.get_data()
        sv = s.VirtualAddress + base
        for o in range(0, len(d) - 3, 4):
            v = int.from_bytes(d[o:o + 4], "little")
            if tlo <= v < thi:
                seeds.add(v)
        print(f"  {nm.decode()}: {len(seeds)} cumulative code pointers "
              f"(from 0x{sv:x})")
    raw = pe.get_data(VTABLE - base, 14 * 4)
    vt = [int.from_bytes(raw[i * 4:i * 4 + 4], "little") for i in range(14)]
    vt = [v for v in vt if tlo <= v < thi]
    seeds |= set(vt)
    seeds = sorted(seeds)
    print(f"main vtable: {' '.join(f'0x{s:x}' for s in vt)}")
    print(f"{len(seeds)} total seeds")

    funcs = {}
    todo = list(seeds)
    seen = set()
    while todo:
        f = todo.pop()
        if f in seen or not (tlo <= f < thi):
            continue
        seen.add(f)
        cb, wn, calls, ins_n, end = 0, 0, [], 0, f
        imm_consts = defaultdict(int)
        va = f
        visited = set()
        stack = [f]
        while stack:
            va = stack.pop()
            if va in visited or not (tlo <= va < thi):
                continue
            buf = at(va, min(4096, thi - va))
            for ins in md.disasm(buf, va):
                if ins.address in visited:
                    break
                visited.add(ins.address)
                ins_n += 1
                end = max(end, ins.address + ins.size)
                for op in ins.operands:
                    if op.type == capstone.x86.X86_OP_IMM:
                        v = op.imm & 0xffffffff
                        if CODEBOOK[0] <= v < CODEBOOK[1]:
                            cb += 1
                        elif WINDOW[0] <= v < WINDOW[1]:
                            wn += 1
                        elif 16 <= v <= 8192:
                            imm_consts[v] += 1
                    elif op.type == capstone.x86.X86_OP_MEM:
                        d = op.mem.disp & 0xffffffff
                        if CODEBOOK[0] <= d < CODEBOOK[1]:
                            cb += 1
                        elif WINDOW[0] <= d < WINDOW[1]:
                            wn += 1
                if ins.mnemonic == "call":
                    o = ins.operands[0]
                    if o.type == capstone.x86.X86_OP_IMM:
                        t = o.imm & 0xffffffff
                        calls.append(t)
                        if t not in seen:
                            todo.append(t)
                elif ins.mnemonic.startswith("j"):
                    o = ins.operands[0]
                    if o.type == capstone.x86.X86_OP_IMM:
                        stack.append(o.imm & 0xffffffff)
                    if ins.mnemonic == "jmp":
                        break
                elif ins.mnemonic in STOP:
                    break
        funcs[f] = {"start": f, "end": end, "size": end - f, "ins": ins_n,
                    "codebook": cb, "window": wn,
                    "calls": sorted(set(calls)),
                    "consts": sorted(imm_consts, key=lambda k: -imm_consts[k])[:8]}

    print(f"\n{len(funcs)} functions reached from the vtable\n")
    order = sorted(funcs.values(), key=lambda d: (-d["codebook"], -d["window"]))
    print(f"  {'start':>12s}{'size':>7s}{'ins':>6s}{'codebk':>8s}{'window':>8s}"
          f"   notable immediates")
    for d in order[:a.top]:
        cs = " ".join(str(c) for c in d["consts"][:6])
        print(f"  0x{d['start']:08x}{d['size']:>7d}{d['ins']:>6d}"
              f"{d['codebook']:>8d}{d['window']:>8d}   {cs}")

    hot = [d for d in order if d["codebook"] > 0]
    print(f"\n  {len(hot)} function(s) reference the RATE-SPECIFIC codebooks")
    hw = [d for d in order if d["window"] > 0]
    print(f"  {len(hw)} function(s) reference the shared WINDOW table")

    covered = sorted((d["start"], d["end"]) for d in funcs.values())
    merged = []
    for s, e in covered:
        if merged and s <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    tot = sum(e - s for s, e in merged)
    print(f"\n  coverage {tot:,} of {thi-tlo:,} .text bytes "
          f"({100.0*tot/(thi-tlo):.1f}%)")
    gaps = []
    prev = tlo
    for s, e in merged:
        if s - prev >= 64:
            gaps.append((prev, s - prev))
        prev = max(prev, e)
    if thi - prev >= 64:
        gaps.append((prev, thi - prev))
    gaps.sort(key=lambda t: -t[1])
    print(f"  {len(gaps)} UNCLAIMED gaps >=64 B; largest:")
    for g, n in gaps[:8]:
        print(f"    0x{g:08x}  {n:,} B")

    if a.dump:
        va = int(a.dump, 0)
        print(f"\nDISASSEMBLY 0x{va:x}")
        for ins in md.disasm(at(va, 700), va):
            print(f"  0x{ins.address:08x}  {ins.mnemonic:<7s} {ins.op_str}")

    p = DATA / "synth_find_decoder.json"
    p.write_text(json.dumps({f"0x{k:x}": v for k, v in funcs.items()}, indent=1),
                 encoding="utf-8")
    print(f"\nwrote {p}")
    pe.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
