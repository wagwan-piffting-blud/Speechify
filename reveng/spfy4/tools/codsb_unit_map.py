"""Find the unit -> codsb FRAME map in `useld`.

## Why the earlier negative was unsound

`codsb_frame_size.py` rejected the 20-byte record's lanes 0-2 on two tests:

    byte-offset reading   divisibility by the frame size sat at chance -- VALID,
                          it is not a byte offset
    frame-index reading   max(value) * framesize overshot the body by 7.8x

The second test used the **MAX**, which is exactly the statistic a sentinel
destroys. The observed max was 16,777,205 = 0xFFFFF5, eleven short of the 24-bit
ceiling -- that is what an "unused / invalid" marker looks like, not a position.
A frame index also has no reason to divide by anything, so the first test says
nothing about it.

## The test that can actually fail

If lanes 0-2 are a frame index into a body of N frames laid out as consecutive
units, then ALL of these must hold at once:

    * the overwhelming majority of values are < N          (in range)
    * sorting them and differencing gives SMALL POSITIVE gaps (unit lengths)
    * those gaps sum to approximately N                    (the units tile)
    * the mean gap matches N / n_units = 2.94 frames

Random 24-bit values fail every one: only 7% would fall under N, and their
sorted gaps would average ~40 frames, summing to 16.7M rather than 1.23M.

Both the 20-byte and 10-byte records are swept at every aligned position and
width so a wrong guess shows up as a different field winning.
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

PACKS = {
    "RS4": {
        "useld": r"/home/wags/.wine/drive_c/Program Files (x86)/ScanSoft/RealSpeakSolov4/speech/components/data/us_tom_full.dat",
        "codsb": r"/home/wags/.wine/drive_c/Program Files (x86)/ScanSoft/RealSpeakSolov4/speech/components/data/vf_tom_full_155mrf22_270_06.dat",
        "n_off": 0x6ed674, "r10": 10, "r20": 20,
    },
    "NextUp": {
        "useld": r"/home/wags/.wine/drive_c/Program Files (x86)/NextUp-ScanSoft/speech/components/data/us_tom_full.dat",
        "codsb": r"/home/wags/.wine/drive_c/Program Files (x86)/NextUp-ScanSoft/speech/components/data/vf_tom_full_155mrf22_270_06.dat",
        "n_off": 0x1e002e0, "r10": 8, "r20": 16,
    },
}
HDR = 0x90
CODSB_TOC = 41176
FRAME_BYTES = 49
FRAME_SAMPLES = 320
SR = 22050.0


def load(pack):
    b = Path(pack["useld"]).read_bytes()
    n = struct.unpack_from("<I", b, HDR + pack["n_off"])[0]
    t_a = HDR + pack["n_off"] + 4
    ra, rb = pack["r10"], pack["r20"]
    t_b = t_a + ((n * ra + 3) & ~3)
    a = np.frombuffer(b[t_a:t_a + n * ra], np.uint8).reshape(-1, ra)
    c = np.frombuffer(b[t_b:t_b + n * rb], np.uint8).reshape(-1, rb)
    body = Path(pack["codsb"]).stat().st_size - CODSB_TOC
    return n, a, c, body // FRAME_BYTES


def field(arr, k, w):
    v = np.zeros(len(arr), np.int64)
    for j in range(w):
        v |= arr[:, k + j].astype(np.int64) << (8 * j)
    return v


def score(v, nframes, n_units):
    """-> dict of the four properties a frame index must satisfy."""
    inr = v[(v >= 0) & (v < nframes)]
    frac = len(inr) / max(len(v), 1)
    if len(inr) < 100:
        return {"in_range": frac, "ok": False}
    s = np.sort(inr)
    d = np.diff(s)
    pos = d[d > 0]
    return {
        "in_range": frac,
        "distinct": int(len(np.unique(inr))),
        "span": int(s[-1] - s[0]),
        "cover": float((s[-1] - s[0]) / nframes),
        "mean_gap": float(pos.mean()) if len(pos) else 0.0,
        "med_gap": float(np.median(pos)) if len(pos) else 0.0,
        "exp_gap": nframes / n_units,
        "ok": (frac > 0.90 and 0.85 < (s[-1] - s[0]) / nframes <= 1.0
               and len(pos) and pos.mean() < 4.0 * nframes / n_units),
    }


def main():
    ap = argparse.ArgumentParser()
    a = ap.parse_args()
    out = {}

    for name, pack in PACKS.items():
        n, a10, a20, nframes = load(pack)
        print("=" * 78)
        print(f"[{name}] {n:,} units, {nframes:,} frames of {FRAME_BYTES} B")
        print(f"  expected frames/unit = {nframes/n:.3f} "
              f"({1000*nframes/n*FRAME_SAMPLES/SR:.1f} ms)")
        rec = {}
        best = None
        for tag, arr in (("r%d" % pack["r10"], a10), ("r%d" % pack["r20"], a20)):
            for w in (3, 4):
                for k in range(arr.shape[1] - w + 1):
                    v = field(arr, k, w)
                    sc = score(v, nframes, n)
                    key = f"{tag}[{k}:{k+w}]"
                    rec[key] = sc
                    if sc.get("ok"):
                        if best is None or sc["in_range"] > best[1]["in_range"]:
                            best = (key, sc, v)
        print(f"\n  {'field':>12s}{'in-range':>10s}{'span/N':>9s}"
              f"{'mean gap':>10s}{'med':>6s}{'':>4s}")
        for key, sc in rec.items():
            if sc["in_range"] < 0.5:
                continue
            print(f"  {key:>12s}{100*sc['in_range']:>9.2f}%"
                  f"{sc.get('cover',0):>9.3f}{sc.get('mean_gap',0):>10.2f}"
                  f"{sc.get('med_gap',0):>6.0f}"
                  f"{'  <== FITS' if sc.get('ok') else ''}")
        if best:
            key, sc, v = best
            print(f"\n  ⭐ {key}: {100*sc['in_range']:.2f}% in range, "
                  f"covers {100*sc['cover']:.1f}% of the body, "
                  f"mean gap {sc['mean_gap']:.2f} vs expected {sc['exp_gap']:.2f}")
            sent = v[(v < 0) | (v >= nframes)]
            print(f"     {len(sent):,} out-of-range values "
                  f"({100*len(sent)/len(v):.2f}%)"
                  + (f", e.g. 0x{int(sent[0]):x}" if len(sent) else ""))
            np.save(DATA / f"unit_frames_{name}.npy", v)
            print(f"     saved {DATA / f'unit_frames_{name}.npy'}")
        else:
            print("\n  no field satisfies all four properties")
        out[name] = {k: v for k, v in rec.items() if v["in_range"] >= 0.5}

    print("\n" + "=" * 78)
    print("READ")
    print("  A field that is >90% in range, spans ~the whole body, and whose")
    print("  sorted gaps average the expected frames-per-unit IS the map.")
    print("  Random 24-bit data puts only ~7% in range and averages ~40.")
    p = DATA / "codsb_unit_map.json"
    p.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(f"\nwrote {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
