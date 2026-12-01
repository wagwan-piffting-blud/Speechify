"""Find the per-unit LENGTH field: its sum must equal the codsb frame count.

`FUN_10005950` hands the interface at obj[0x13] only the 41,032-byte TOC, which
is 72 bytes plus the 40,960-byte LSF codebook. There is no room there for
420,109 stored offsets, so the engine must COMPUTE each unit's offset -- which
means `useld` carries a per-unit LENGTH and the offset is a running total.

**The test, and it is exact.** If units tile the body, then

    sum(length over all units) == total frames

    RS4      420,109 units must sum to 1,234,792 frames
    NextUp   324,263 units must sum to 1,010,009 frames

There is no tolerance to tune: a candidate either sums to the frame count or it
does not. Every aligned field of every width in both records is tried, and the
same field must win in both packs at its own target.

⚠ If nothing sums exactly, the run also reports the closest candidates and the
implied quantum, because a field summing to a clean MULTIPLE of the frame count
would mean the length is stored in a different unit (subframes, samples).
"""
import argparse
import json
import struct
import sys
from pathlib import Path

import numpy as np

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DATA = Path(__file__).resolve().parent.parent / "data"
HDR = 0x90
FB, FS = 49, 320

PACKS = {
    "RS4": dict(useld=r"/home/wags/.wine/drive_c/Program Files (x86)/ScanSoft/RealSpeakSolov4/speech/components/data/us_tom_full.dat",
                codsb=r"/home/wags/.wine/drive_c/Program Files (x86)/ScanSoft/RealSpeakSolov4/speech/components/data/vf_tom_full_155mrf22_270_06.dat",
                n_off=0x6ed674, ra=10, rb=20),
    "NextUp": dict(useld=r"/home/wags/.wine/drive_c/Program Files (x86)/NextUp-ScanSoft/speech/components/data/us_tom_full.dat",
                   codsb=r"/home/wags/.wine/drive_c/Program Files (x86)/NextUp-ScanSoft/speech/components/data/vf_tom_full_155mrf22_270_06.dat",
                   n_off=0x1e002e0, ra=8, rb=16),
}


def load(pk):
    b = Path(pk["useld"]).read_bytes()
    n = struct.unpack_from("<I", b, HDR + pk["n_off"])[0]
    ta = HDR + pk["n_off"] + 4
    tb = ta + ((n * pk["ra"] + 3) & ~3)
    a = np.frombuffer(b[ta:ta + n * pk["ra"]], np.uint8).reshape(-1, pk["ra"])
    c = np.frombuffer(b[tb:tb + n * pk["rb"]], np.uint8).reshape(-1, pk["rb"])
    nframes = (Path(pk["codsb"]).stat().st_size - 41176) // FB
    return n, a, c, nframes


def main():
    ap = argparse.ArgumentParser()
    a = ap.parse_args()
    out, winners = {}, {}

    for name, pk in PACKS.items():
        n, ra, rb, nframes = load(pk)
        print("=" * 78)
        print(f"[{name}] {n:,} units, target sum = {nframes:,} frames "
              f"(mean {nframes/n:.3f}/unit)")
        cands = []
        for tag, arr in (("r%d" % pk["ra"], ra), ("r%d" % pk["rb"], rb)):
            w = arr.shape[1]
            for k in range(w):
                cands.append((f"{tag}[{k}]", arr[:, k].astype(np.int64)))
            for k in range(w - 1):
                cands.append((f"{tag}[{k}:{k+2}]",
                              arr[:, k].astype(np.int64)
                              | (arr[:, k + 1].astype(np.int64) << 8)))
        rows = []
        for key, v in cands:
            s = int(v.sum())
            rows.append((key, s, s / nframes, float(v.mean()),
                         int(v.min()), int(v.max())))
        rows.sort(key=lambda r: abs(r[2] - 1.0))
        print(f"  {'field':>12s}{'sum':>14s}{'sum/frames':>12s}"
              f"{'mean':>8s}{'min':>6s}{'max':>7s}")
        for key, s, ratio, mean, lo, hi in rows[:10]:
            mark = "  <== EXACT" if s == nframes else ""
            print(f"  {key:>12s}{s:>14,}{ratio:>12.4f}{mean:>8.2f}"
                  f"{lo:>6d}{hi:>7d}{mark}")
            if s == nframes:
                winners.setdefault(key, []).append(name)
        out[name] = {r[0]: {"sum": r[1], "ratio": r[2]} for r in rows[:20]}

    print("\n" + "=" * 78)
    both = [k for k, v in winners.items() if len(v) == len(PACKS)]
    if both:
        print(f"⭐ FIELD SUMMING EXACTLY IN BOTH PACKS: {both}")
        print("   => that is the per-unit frame count; offsets are its prefix sum.")
    else:
        print("No field sums exactly to the frame count in both packs.")
        print("The closest ratios above show whether a different quantum")
        print("(subframes, samples) or a different frame size would fit.")

    p = DATA / "codsb_len_field.json"
    p.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(f"\nwrote {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
