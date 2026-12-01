#!/usr/bin/env python3
"""Keep the units the DP picks, plus a floor per context. Drop the rest.

⭐ THIS IS THE CUT THAT FITS. Chunk-granularity trimming cannot reach 100 MiB
without discarding audio the engine demonstrably uses: only 8.9% of units are
ever picked, but they are spread across 62.8% of chunks holding 78.3% of the
bytes, and `--drop-chunks` is all-or-nothing. Cutting at the UNIT span keeps the
same units in a fraction of the audio -- 54,215 picked units are ~23 MB.

    floor  0: 54,215 units -> 21.9 MiB      (picks only; no cover for new text)
    floor  6: 172,252      -> 75.2 MiB
    floor  8: 210,236      -> 90.8 MiB      (jill ships 185,475 units)

⚠ A UNIT NOBODY PICKED IS "UNSEEN", NOT "USELESS" -- the sample is 1,588
held-out sentences and the pick count was still climbing at the end of it. That
is exactly what the FLOOR is for: every preselection group keeps `--floor`
candidates whether the sample reached them or not, so unseen text still has a
pool. Picks decide WHICH ones survive, not whether the context survives.

⚠ ANCHORS FOLLOW THE UNITS, and that is the trap that sank the previous attempt.
`vb_tokendedup --keep 3` deliberately deleted word occurrences and took `_WORD_`
from 39,951 to 9,234; here nothing is dropped for being a repeat, so an anchor
only goes if its own units did. `SPFY_DUMP_PATH` reports the WORD and SYL hops,
so anchors real speech uses are picked units too.

    py vb_pickgate.py --voice /home/wags/ctmp/crsmara_pk1618 \\
        --picks /home/wags/ctmp/picks_heldout.json --floor 8 \\
        --out /home/wags/ctmp/drop_pick8.json
"""
import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

import vb_vin as V      # noqa: E402
import vb_listen as L   # noqa: E402
import vb_prsl as P     # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def resolve(spec):
    if not L.VOICES:
        L.VOICES = L.discover()
    d = L.VOICES.get(spec)
    if d is not None:
        return Path(d), spec
    p = Path(spec)
    vins = sorted(p.glob("*.vin"))
    if not vins:
        raise SystemExit(f"{spec}: not a registry voice and no .vin inside")
    return p, vins[0].stem


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", required=True)
    ap.add_argument("--picks", required=True)
    ap.add_argument("--floor", type=int, default=8,
                    help="candidates every preselection group keeps even if "
                         "the pick sample never reached it")
    ap.add_argument("--rvc-prefix", default="st2",
                    help="⚠ our synthetic stems are st2_, not rvc_. With the "
                         "wrong prefix the real-before-converted top-up is "
                         "inert and her own recordings are dropped on equal "
                         "terms with StyleTTS2 copies")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    d, stem = resolve(a.voice)
    vin = V.Riff(V.read_encoded(d / f"{stem}.vin"))
    ver, ud = V.unit_version(vin)
    stride = V.UNIT_LAYOUT[ver]["size"]
    n = len(ud) // stride
    raw = np.frombuffer(ud, dtype=np.uint8, count=n * stride).reshape(n, stride)
    off = dict((f[0], f[1]) for f in V.UNIT_FIELDS[ver])
    o = off["file_idx"]
    fi = (raw[:, o].astype(np.int64) | (raw[:, o + 1].astype(np.int64) << 8))

    import struct
    vdb = V.Riff(V.read_encoded(d / f"{stem}8.vdb"))
    ix = vdb.get(b"indx")
    cnt = struct.unpack_from("<I", ix, 0)[0]
    p, ents = 4, []
    for _ in range(cnt):
        p += 4
        nl = struct.unpack_from("<H", ix, p)[0]
        p += 2
        ents.append(ix[p:p + nl].decode("latin-1", "replace"))
        p += nl
    synth = np.array([ents[int(f)].split("~")[0].startswith((a.rvc_prefix, "rvc_"))
                      if int(f) < len(ents) else False for f in fi])

    picks = json.load(open(a.picks, encoding="utf-8"))
    keep = np.zeros(n, dtype=bool)
    for u in picks:
        u = int(u)
        if 0 <= u < n:
            keep[u] = True
    n_pick = int(keep.sum())

    prsl = P.decode_prsl(vin.get(b"prsl")) if vin.get(b"prsl") else []
    added = 0
    for _key, cands in prsl:
        cs = [int(u) for u in cands if 0 <= int(u) < n]
        have = sum(1 for u in cs if keep[u])
        if have >= a.floor:
            continue
        # her recordings before converted ones, matching --rvc-policy prefer-real
        for u in sorted((u for u in cs if not keep[u]),
                        key=lambda z: (1 if synth[z] else 0, z)):
            keep[u] = True
            added += 1
            have += 1
            if have >= a.floor:
                break

    # ⚠ uid 0 and the last uid are structural; the patch tools refuse to gate
    # them and a drop list that names them just produces a warning.
    keep[0] = keep[n - 1] = True
    drop = np.flatnonzero(~keep)
    print(f"{stem}: {n:,} units")
    print(f"  picked by the sample   {n_pick:,} ({100.0 * n_pick / n:.1f}%)")
    print(f"  added for the floor {a.floor}  {added:,}")
    print(f"  KEEP {int(keep.sum()):,} ({100.0 * keep.mean():.1f}%)   "
          f"DROP {len(drop):,}")
    print(f"    of the kept, {int((keep & ~synth).sum()):,} are hers and "
          f"{int((keep & synth).sum()):,} synthetic")

    lo = np.array([sum(1 for u in (int(x) for x in cands) if u < n and keep[u])
                   for _k, cands in prsl])
    print(f"  groups under the floor after the gate: "
          f"{int((lo < a.floor).sum()):,} of {len(prsl):,} "
          f"(these had fewer than {a.floor} candidates to begin with)")
    Path(a.out).write_text(json.dumps({"uids": [int(u) for u in drop]}),
                           encoding="utf-8")
    print(f"  wrote {a.out}")


if __name__ == "__main__":
    main()
