"""Sweep the useld 20-byte record for the unit's START SAMPLE and LENGTH.

`FUN_100060f0` (synth vtable-internal, slot +0x34) is the addressing function:

    pos = bias + *param_3            param_3 = unit start IN SAMPLES
    fi  = pos / S - lookback
    *offset = A * fi
    *length = A * ((param_4[0] - 1 + pos) / S - fi + 1)

so the caller supplies (start_sample, length_samples). Every earlier sweep
bounded candidates by the FRAME count (1,234,792); the real bound is
1,234,792 * 320 = 395,133,440 samples, which needs 29 bits.

## Where it must be

The `useld` file is fully accounted for -- 7.26 MB of sections, then N x 10,
then N x 20, totalling ~20.2 MB of a 20,225,396-byte file -- so there is no room
for a separate 1.68 MB position table. The position has to be inside the 20-byte
record, and the only region with enough spare capacity is **lanes 6-17**, the
"12 x 7-bit" run previously read as an acoustic feature vector. Twelve lanes
bounded 0..127 is exactly what a bit-packed field looks like when you slice it
on byte boundaries, so that reading was never tested against this bound.

This tool tries the record as a BIT STREAM rather than as byte lanes: every
start bit and every width from 20 to 32, MSB- and LSB-first, scored on

    * >= 99% of values below the total sample count
    * sorted values spanning >= 90% of it
    * mean gap close to total/n_units (940.5 for RS4, 996.7 for NextUp)

⚠ The same (start, width, order) must win in BOTH packs. A 20-byte record has
160 bit positions and 13 widths; a 4160-cell sweep will manufacture single-pack
hits, so one pack agreeing means nothing.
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
    n = struct.unpack_from("<I", b, 0x90 + pk["n_off"])[0]
    ta = 0x90 + pk["n_off"] + 4
    tb = ta + ((n * pk["ra"] + 3) & ~3)
    rb = pk["rb"]
    arr = np.frombuffer(b[tb:tb + n * rb], np.uint8).reshape(-1, rb)
    nframes = (Path(pk["codsb"]).stat().st_size - 41176) // FB
    return n, arr, nframes * FS


def bits_of(arr, msb):
    return np.unpackbits(arr, axis=1, bitorder="big" if msb else "little")


def take(bits, start, width, msb):
    seg = bits[:, start:start + width].astype(np.int64)
    if msb:
        w = 1 << np.arange(width - 1, -1, -1)
    else:
        w = 1 << np.arange(width)
    return (seg * w).sum(axis=1)


def score(v, total, n):
    inr = (v >= 0) & (v < total)
    f = float(inr.mean())
    if f < 0.99:
        return None
    s = np.sort(v[inr])
    cov = float(s[-1] / total)
    d = np.diff(s)
    pos = d[d > 0]
    if not len(pos):
        return None
    mg = float(pos.mean())
    exp = total / n
    if cov < 0.90 or not (0.5 * exp < mg < 2.0 * exp):
        return None
    return {"in_range": f, "cover": cov, "mean_gap": mg, "exp_gap": exp}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--wmin", type=int, default=20)
    ap.add_argument("--wmax", type=int, default=32)
    a = ap.parse_args()

    hits = {}
    for name, pk in PACKS.items():
        n, arr, total = load(pk)
        nbits = arr.shape[1] * 8
        print("=" * 78)
        print(f"[{name}] {n:,} units, {total:,} samples, "
              f"expected gap {total/n:.1f}")
        found = []
        for msb in (False, True):
            bits = bits_of(arr, msb)
            for w in range(a.wmin, a.wmax + 1):
                for st in range(0, nbits - w + 1):
                    sc = score(take(bits, st, w, msb), total, n)
                    if sc:
                        sc.update({"start": st, "width": w, "msb": msb})
                        found.append(sc)
        found.sort(key=lambda s: -s["cover"])
        print(f"  {len(found)} candidate(s)")
        for s in found[:10]:
            print(f"    bit {s['start']:>3d} w{s['width']:<3d} "
                  f"{'MSB' if s['msb'] else 'LSB'}  in-range {100*s['in_range']:.2f}%"
                  f"  cover {s['cover']:.4f}  mean gap {s['mean_gap']:.1f}"
                  f"  (exp {s['exp_gap']:.1f})")
        hits[name] = found

    print("\n" + "=" * 78)
    keys = {name: {(s["start"], s["width"], s["msb"]) for s in v}
            for name, v in hits.items()}
    common = set.intersection(*keys.values()) if len(keys) > 1 else set()
    print("LAYOUTS PASSING IN BOTH PACKS:", sorted(common) if common else "NONE")
    if not common:
        print("  => the position is not a plain bit-field of the 20-byte record.")
        print("     Fall back to the live hook on 0x100060f0 for ground truth.")
    DATA.joinpath("useld_pos_sweep.json").write_text(
        json.dumps({k: v[:20] for k, v in hits.items()}, indent=1),
        encoding="utf-8")
    print(f"\nwrote {DATA / 'useld_pos_sweep.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
