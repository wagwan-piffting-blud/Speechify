"""Diff the three ScanSoft `synth_*` sibling decoders to localize the codec's
rate-dependent parameters.

RealSpeakSolo v4 ships three synthesizers built the same day at nearly the same
size:

    synth_155mrf22.dll  110,686 B   22 kHz   <- the one that decodes Tom's codsb
    synth_112mrf16.dll  110,686 B   16 kHz
    synth_83swf11.dll   110,684 B   11 kHz

Same source, different compile-time constants. So every byte that DIFFERS is a
codec/rate parameter and every byte that MATCHES is shared machinery. That
turns "find the frame format" from a reverse-engineering search into a diff.

⚠ Names are `<X>mrf<rate>` / `<X>swf<rate>`. `mrf` and `swf` are different coder
FAMILIES, so 83swf11 may differ structurally rather than only numerically —
which the pairwise counts below will show directly.

Compares at equal RVA via the PE section table rather than by file offset, so a
shifted layout cannot masquerade as a difference.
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

RS4 = Path(r"/home/wags/.wine/drive_c/Program Files (x86)/ScanSoft/RealSpeakSolov4/speech/components/synthesizer")
NUP = Path(r"/home/wags/.wine/drive_c/Program Files (x86)/NextUp-ScanSoft/speech/components/synthesizer")

DLLS = {
    "155mrf22": RS4 / "synth_155mrf22.dll",
    "112mrf16": RS4 / "synth_112mrf16.dll",
    "83swf11": RS4 / "synth_83swf11.dll",
}

# Rates a decoder of this family would plausibly hardcode.
RATES = [8000, 11025, 12000, 16000, 22050, 24000, 32000, 44100]


def load(p):
    pe = pefile.PE(str(p), fast_load=True)
    secs = {}
    for s in pe.sections:
        nm = s.Name.rstrip(b"\x00").decode("ascii", "replace")
        secs[nm] = {
            "rva": s.VirtualAddress,
            "vsize": s.Misc_VirtualSize,
            "raw": s.PointerToRawData,
            "rsize": s.SizeOfRawData,
            "data": s.get_data(),
        }
    base = pe.OPTIONAL_HEADER.ImageBase
    pe.close()
    return base, secs


def runs(mask):
    """-> list of (start, length) for each True run in `mask`."""
    out, i, n = [], 0, len(mask)
    while i < n:
        if mask[i]:
            j = i
            while j + 1 < n and mask[j + 1]:
                j += 1
            out.append((i, j - i + 1))
            i = j + 1
        else:
            i += 1
    return out


def as_scalars(a, b, off):
    """Interpret a short differing run every plausible way, side by side."""
    rows = []
    for w, dt, nm in ((2, "<u2", "u16"), (4, "<u4", "u32"), (4, "<f4", "f32")):
        if len(a) >= w and off % w == 0:
            va = np.frombuffer(a[:len(a) // w * w], dt)
            vb = np.frombuffer(b[:len(b) // w * w], dt)
            if len(va) <= 6:
                fa = " ".join(f"{x:.6g}" for x in va)
                fb = " ".join(f"{x:.6g}" for x in vb)
                rows.append(f"{nm}: [{fa}] -> [{fb}]")
    return rows


def scan_rates(secs, tag):
    """Where does each DLL hardcode a sample rate?"""
    hits = {}
    for nm, s in secs.items():
        d = s["data"]
        for r in RATES:
            for w, dt in ((2, "<u2"), (4, "<u4")):
                if r > 0xffff and w == 2:
                    continue
                pat = int(r).to_bytes(w, "little")
                pos, i = [], d.find(pat)
                while i >= 0 and len(pos) < 12:
                    pos.append(s["rva"] + i)
                    i = d.find(pat, i + 1)
                if pos:
                    hits.setdefault(f"{r}/{dt}", []).extend(
                        [(nm, p) for p in pos])
    return hits


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-runs", type=int, default=40,
                    help="differing runs to print per section")
    a = ap.parse_args()

    loaded = {}
    for k, p in DLLS.items():
        if not p.exists():
            print(f"MISSING {p}")
            return 1
        loaded[k] = load(p)
        base, secs = loaded[k]
        print(f"{k:>10s}  base 0x{base:x}  " +
              "  ".join(f"{n}@0x{s['rva']:x}/{s['vsize']}"
                        for n, s in secs.items()))

    out = {}
    ref = "155mrf22"
    rbase, rsecs = loaded[ref]

    for other in ("112mrf16", "83swf11"):
        obase, osecs = loaded[other]
        print("\n" + "=" * 78)
        print(f"{ref}  vs  {other}")
        rec = {}
        for nm in rsecs:
            if nm not in osecs:
                print(f"  [{nm}] absent in {other}")
                continue
            ra, ob = rsecs[nm], osecs[nm]
            if ra["rva"] != ob["rva"]:
                print(f"  [{nm}] RVA differs 0x{ra['rva']:x} vs 0x{ob['rva']:x}"
                      " — not comparable at equal RVA")
                continue
            n = min(len(ra["data"]), len(ob["data"]))
            x = np.frombuffer(ra["data"][:n], np.uint8)
            y = np.frombuffer(ob["data"][:n], np.uint8)
            d = x != y
            nd = int(d.sum())
            rec[nm] = {"bytes": n, "differ": nd,
                       "pct": round(100.0 * nd / max(n, 1), 3)}
            print(f"\n  [{nm}] {n:,} B compared, {nd:,} differ "
                  f"({100.0*nd/max(n,1):.2f}%)")
            if nd == 0 or nd == n:
                continue
            rr = runs(d)
            rec[nm]["runs"] = len(rr)
            print(f"    {len(rr):,} differing runs; "
                  f"longest {max(l for _, l in rr)} B")
            # Short runs are the interesting ones: isolated constants.
            short = [(s, l) for s, l in rr if l <= 8]
            print(f"    {len(short):,} runs <= 8 B (isolated constants)")
            for s, l in rr[:a.max_runs]:
                rva = ra["rva"] + s
                va = ra["data"][s:s + l]
                vb = ob["data"][s:s + l]
                line = (f"    +0x{rva:06x} ({l:3d} B)  "
                        f"{va[:12].hex()} -> {vb[:12].hex()}")
                sc = as_scalars(va, vb, s) if l <= 8 else []
                print(line + ("   " + " | ".join(sc) if sc else ""))
            if len(rr) > a.max_runs:
                print(f"    ... {len(rr)-a.max_runs:,} more runs not shown")
        out[f"{ref}_vs_{other}"] = rec

    print("\n" + "=" * 78)
    print("HARDCODED SAMPLE RATES (equal-RVA search per DLL)")
    for k in DLLS:
        _, secs = loaded[k]
        h = scan_rates(secs, k)
        keep = {kk: vv for kk, vv in h.items()
                if not kk.startswith(("8000/", "12000/", "24000/", "32000/"))}
        print(f"\n  [{k}]")
        for kk in sorted(keep):
            locs = ", ".join(f"{nm}+0x{p:x}" for nm, p in keep[kk][:6])
            print(f"    {kk:>14s}  x{len(keep[kk]):<3d}  {locs}")
    out["rates"] = {k: {kk: [[nm, int(p)] for nm, p in vv]
                        for kk, vv in scan_rates(loaded[k][1], k).items()}
                    for k in DLLS}

    print("\n" + "=" * 78)
    print("READ")
    print("  A LOW differing-byte % between 155mrf22 and 112mrf16 means the two")
    print("  are the same algorithm with different constants — then every short")
    print("  differing run is a codec parameter (frame size, table dimension,")
    print("  filter order) and the codsb frame format follows from them.")
    print("  A HIGH % means the builds diverge structurally and the diff cannot")
    print("  shortcut the decode.")

    p = DATA / "synth_sibling_diff.json"
    p.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(f"\nwrote {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
