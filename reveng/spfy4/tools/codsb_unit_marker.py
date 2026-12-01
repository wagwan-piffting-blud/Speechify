"""Find unit boundaries in the codsb bitstream itself.

The unit -> (offset, length) map is not in `useld` (both tables tested) and the
interface `FUN_10005b60` calls is not the voice font's main vtable. But the
boundaries may be recoverable from the stream directly.

**The reasoning.** If each unit is coded independently, its FIRST frame has no
adaptive-codebook history to predict from, so the encoder cannot use the pitch
contribution there. Codecs mark that with a reserved field value -- typically
pitch gain index 0, or a degenerate lag.

**The prediction, and it is sharp.** Unit starts must occur exactly once per
unit, so a marker value's frequency is fixed in advance by numbers we already
know and did not fit:

    RS4      420,109 units / 1,234,792 frames = 34.03% of frames
    NextUp   324,263 units / 1,010,009 frames = 32.10% of frames

⚠ Both packs must agree, each at ITS OWN predicted rate, on the SAME field. One
pack matching is a coincidence a 41-field sweep will manufacture; two packs
matching different targets on one field is not.

⚠ A marker only gives boundaries, not lengths-in-order. That is enough to cut
the corpus: consecutive markers delimit units.
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DATA = Path(__file__).resolve().parent.parent / "data"
HDR = 41176
FB = 49
NB = 392

W17 = [8, 8, 8, 8, 8,
       9, 8, 5, 20, 6, 4, 17, 4, 17,
       5, 8, 5, 20, 6, 4, 17, 4, 17,
       9, 8, 5, 20, 6, 4, 17, 4, 17,
       5, 8, 5, 20, 6, 4, 17, 4, 17]

PACKS = {
    "RS4": (r"/home/wags/.wine/drive_c/Program Files (x86)/ScanSoft/RealSpeakSolov4/speech/components/data/vf_tom_full_155mrf22_270_06.dat", 420109),
    "NextUp": (r"/home/wags/.wine/drive_c/Program Files (x86)/NextUp-ScanSoft/speech/components/data/vf_tom_full_155mrf22_270_06.dat", 324263),
}


def unpack_all(path, limit):
    body = np.fromfile(path, dtype=np.uint8)[HDR:]
    n = len(body) // FB
    if limit:
        n = min(n, limit)
    seg = body[:n * FB].reshape(n, FB)
    bits = np.unpackbits(seg, axis=1, bitorder="little")[:, :NB]
    out = np.zeros((n, len(W17)), np.int64)
    p = 0
    for i, w in enumerate(W17):
        out[:, i] = (bits[:, p:p + w].astype(np.int64)
                     * (1 << np.arange(w))).sum(axis=1)
        p += w
    return out, len(body) // FB


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--tol", type=float, default=0.15,
                    help="relative tolerance on the predicted rate")
    a = ap.parse_args()

    res = {}
    for name, (path, nunits) in PACKS.items():
        v, nframes = unpack_all(path, a.limit)
        used = v.shape[0]
        target = nunits / nframes
        print("=" * 78)
        print(f"[{name}] {nframes:,} frames, {nunits:,} units  "
              f"=> unit starts should be {100*target:.2f}% of frames")
        print(f"  scanned {used:,} frames")
        hits = {}
        for i, w in enumerate(W17):
            col = v[:, i]
            vals, cnt = np.unique(col, return_counts=True)
            j = int(np.argmax(cnt))
            frac = cnt[j] / used
            if abs(frac - target) / target <= a.tol and cnt[j] > 1000:
                hits[i] = {"value": int(vals[j]), "frac": float(frac),
                           "bits": w}
        print(f"  {'field':>6s}{'bits':>6s}{'top value':>11s}{'freq':>9s}"
              f"{'vs target':>11s}")
        for i, h in hits.items():
            print(f"  {i:>6d}{h['bits']:>6d}{h['value']:>11d}"
                  f"{100*h['frac']:>8.2f}%{h['frac']/target:>10.3f}x")
        if not hits:
            print("    none within tolerance")
        res[name] = {"target": target, "hits": hits}

    print("\n" + "=" * 78)
    common = (set(res["RS4"]["hits"]) & set(res["NextUp"]["hits"])
              if all("hits" in r for r in res.values()) else set())
    print("FIELDS HITTING THEIR OWN TARGET IN BOTH PACKS:",
          sorted(common) if common else "NONE")
    for i in sorted(common):
        a1, a2 = res["RS4"]["hits"][i], res["NextUp"]["hits"][i]
        same = a1["value"] == a2["value"]
        print(f"  field {i}: RS4 value {a1['value']} @{100*a1['frac']:.2f}%  "
              f"NextUp value {a2['value']} @{100*a2['frac']:.2f}%  "
              f"{'SAME VALUE' if same else 'different values'}")
    if not common:
        print("  => no per-frame marker. Unit starts are not flagged in the")
        print("     bitstream; the map has to come from the engine.")

    p = DATA / "codsb_unit_marker.json"
    p.write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    print(f"\nwrote {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
