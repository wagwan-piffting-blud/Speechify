#!/usr/bin/env python3
"""Splice a packed hash chunk into a VIN, and check the engine agrees.

`vb_hash_cost` computes the costs and `vb_hash_pack --pairs` lays them out;
this puts the result where the engine reads it. The chunk file already holds
the head/rows/cell sub-chunks, so it IS the chunk body.

The check afterwards is not decoration: a hash miss costs 1000.0, so a chunk
the engine cannot parse degrades to "every cross-recording join forbidden"
without erroring anywhere.

    python vb_hash_apply.py <voice.vin> <hash.chunk>
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

import vb_vin as V  # noqa: E402
import vb_hashio as H  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        return 2
    from pathlib import Path
    vin_p, chunk_p = Path(sys.argv[1]), Path(sys.argv[2])
    blob = chunk_p.read_bytes()

    r = V.Riff(V.read_encoded(vin_p))
    ver, data = V.unit_version(r)
    n_units = len(data) // V.UNIT_LAYOUT[ver]["size"]
    old = r.get(b"hash")
    if not r.set(b"hash", blob):
        print("no hash chunk in this VIN", file=sys.stderr)
        return 1
    out = r.to_bytes()
    r.declared = len(out) - 8
    V.write_encoded(vin_p, r.to_bytes())
    print(f"hash chunk {len(old):,} B -> {len(blob):,} B in {vin_p.name}")

    n_rows, n_cells, rows, cells = H.decode_hash(blob)
    left, right, cost = H.extract_pairs(n_rows, n_cells, rows, cells, n_units)
    f = cost.view("<f4").astype(float)
    print(f"  n_rows {n_rows:,}  n_cells {n_cells:,}  "
          f"pairs readable {left.size:,}")
    import numpy as np
    q = np.percentile(f, [25, 50, 75, 99])
    print(f"  cost p25 {q[0]:.3f}  median {q[1]:.3f}  p75 {q[2]:.3f}  "
          f"p99 {q[3]:.3f}   (tom median 0.871, jill 1.688)")
    if left.size == 0:
        print("  ⛔ nothing readable back -- the engine would treat EVERY "
              "join as a 1000.0 miss", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
