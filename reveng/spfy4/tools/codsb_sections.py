"""Test FUN_1000a730's six sections as the codsb recording/unit offset table.

`FUN_1000a730` hands the engine six arrays, every stride exactly count*4:

    S0  19,185 u32 @ base+0x000000     S3  19,300 u32 @ base+0x374198
    S1  19,185 u32 @ base+0x012bc4     S4  19,300 u32 @ base+0x386f28
    S2 866,948 u32 @ base+0x025788     S5 872,047 u32 @ base+0x399cb8

and the last ends exactly at 0x6ed674, where FUN_100124f0 reads the unit count.
`base` is the mapped useld body, i.e. file + 0x90.

**Why 19,185 is interesting.** 1,234,792 decoded frames / 19,185 = 64.4 frames =
0.93 s, and 19,185 x 0.93 s = 4.98 h -- exactly the duration we decoded. That is
the shape of a RECORDING table, and it matches the VE corpus (26,436 recordings
of ~1.2 s) rather than a half-phone table.

**The test.** A position table must be non-decreasing and must span the body.
Each section is checked against three quanta -- frames, bytes, and samples --
because a wrong quantum is the likeliest failure and shows up as a clean factor.
Sections that are not monotone are reported as such rather than forced.
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DATA = Path(__file__).resolve().parent.parent / "data"
HDR = 0x90
FB, FS, SR = 49, 320, 22050.0

PACKS = {
    "RS4": {
        "useld": r"/home/wags/.wine/drive_c/Program Files (x86)/ScanSoft/RealSpeakSolov4/speech/components/data/us_tom_full.dat",
        "codsb": r"/home/wags/.wine/drive_c/Program Files (x86)/ScanSoft/RealSpeakSolov4/speech/components/data/vf_tom_full_155mrf22_270_06.dat",
        "sections": [(0x000000, 19185), (0x012bc4, 19185), (0x025788, 866948),
                     (0x374198, 19300), (0x386f28, 19300), (0x399cb8, 872047)],
    },
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--emit", type=int, default=-1,
                    help="section index whose offsets to save")
    a = ap.parse_args()
    out = {}

    for name, pk in PACKS.items():
        b = Path(pk["useld"]).read_bytes()
        body = Path(pk["codsb"]).stat().st_size - 41176
        nframes = body // FB
        print("=" * 78)
        print(f"[{name}] codsb body {body:,} B = {nframes:,} frames "
              f"= {nframes*FS/SR/3600:.2f} h")
        rec = {}
        for si, (off, cnt) in enumerate(pk["sections"]):
            v = np.frombuffer(b[HDR + off:HDR + off + cnt * 4], "<u4").astype(np.int64)
            mono = bool(np.all(np.diff(v) >= 0))
            d = np.diff(v)
            pos = d[d > 0]
            print(f"\n  S{si}  {cnt:,} u32 @0x{off:x}   "
                  f"min {int(v.min()):,}  max {int(v.max()):,}  "
                  f"monotone {mono}")
            if not mono:
                bad = int((np.diff(v) < 0).sum())
                print(f"      {bad:,} decreases -> not a position table")
                rec[f"S{si}"] = {"monotone": False, "max": int(v.max())}
                continue
            for q, qn in ((1, "frames"), (FB, "bytes"), (FS, "samples")):
                span = int(v.max()) * (1 if qn == "frames" else 1)
                if qn == "frames":
                    cover = v.max() / nframes
                elif qn == "bytes":
                    cover = v.max() / body
                else:
                    cover = v.max() / (nframes * FS)
                flag = "  <== SPANS THE BODY" if 0.95 <= cover <= 1.0001 else ""
                print(f"      as {qn:>8s}: max/total = {cover:.4f}{flag}")
            print(f"      gaps: n={len(pos):,} mean {pos.mean():.1f} "
                  f"median {np.median(pos):.0f} "
                  f"min {int(pos.min())} max {int(pos.max())}")
            print(f"      as frames that is {pos.mean()*FS/SR*1000:.0f} ms mean, "
                  f"{np.median(pos)*FS/SR*1000:.0f} ms median")
            rec[f"S{si}"] = {"monotone": True, "count": cnt,
                             "max": int(v.max()),
                             "cover_frames": float(v.max() / nframes),
                             "mean_gap": float(pos.mean()) if len(pos) else 0.0}
            if a.emit == si:
                np.save(DATA / f"codsb_offsets_{name}_S{si}.npy", v)
                print(f"      saved -> codsb_offsets_{name}_S{si}.npy")
        out[name] = rec

    print("\n" + "=" * 78)
    print("READ")
    print("  A monotone section whose max covers ~100% of the body IN FRAMES is")
    print("  the offset table, and its gaps are the item lengths. If the max")
    print("  lands at a clean fraction instead, the quantum is wrong, not the")
    print("  table.")
    p = DATA / "codsb_sections.json"
    p.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(f"\nwrote {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
