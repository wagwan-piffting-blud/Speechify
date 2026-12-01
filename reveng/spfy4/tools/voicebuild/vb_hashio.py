#!/usr/bin/env python3
"""READ side of the `hash` chunk. The packer is C and stays C.

`vb_hash.py` held both a decoder and a Python packer; the packer was replaced
by `vb_hash_pack.c` because a row's left-ids can span 150k and probing one
displacement at a time does not terminate in useful time. Deleting the module
took the DECODER with it, and the decoder is still wanted -- `vb_hash_apply`
verifies its own splice with it, and its docstring is right that the check is
not decoration: an unparseable chunk degrades silently to "every
cross-recording join forbidden", which costs 1000 per join and errors nowhere.

So this is the reader alone. Anything that WRITES a chunk goes through
`vb_hash_cost.exe` / `vb_hash_pack.exe`.

Layout (spfy/src/usel/hash.c):

    head : u32 n_rows, u32 n_cells
    rows : n_rows * u32
    cell : n_cells * u32 cells_A   THEN   n_cells * u32 cells_B (f32 cost)

    lookup(l, r):  idx = rows[r] + l
                   hit iff cells_A[idx] == r ;  cost = cells_B[idx]

Blocks OVERLAP in `cells` -- cells_A is the validator -- so a cell belongs to
whichever row its validator names, and the left id is recovered as
`idx - rows[r]`.

Self-check (the count is the vendor's own, printed by vb_hash_pack's verify):

    py vb_hashio.py            # tom must read back 1,621,241 pairs
"""
import struct
import sys

import numpy as np


def decode_hash(blob):
    """(n_rows, n_cells, rows_bytes, cells_bytes) from the hash chunk."""
    import os
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import vb_vin as V
    rows = cells = None
    n_rows = n_cells = 0
    for tag, body, _ in V.split_chunks(blob, 0, len(blob)):
        if tag == b"head":
            n_rows, n_cells = struct.unpack_from("<II", body, 0)
        elif tag == b"rows":
            rows = body
        elif tag == b"cell":
            cells = body
    return n_rows, n_cells, rows, cells


def extract_pairs(n_rows, n_cells, rows, cells, n_units):
    """-> (left[], right[], cost_raw[]) for every stored pair.

    Vectorised: every cell whose validator names a real row IS a pair, and the
    left id follows from the row's displacement. A cell that belongs to no row
    carries a validator outside [0, n_rows), which is what filters the holes.
    """
    if not rows or not cells or n_rows == 0 or n_cells == 0:
        e = np.array([], dtype=np.uint32)
        return e, e, e.view("<u4")
    row = np.frombuffer(rows, dtype="<u4", count=n_rows)
    a = np.frombuffer(cells, dtype="<u4", count=n_cells)
    b = np.frombuffer(cells, dtype="<u4", count=n_cells,
                      offset=n_cells * 4)
    idx = np.nonzero(a < n_rows)[0]
    r = a[idx]
    # ⚠ SIGNED. rows[r] can exceed idx for a cell claimed by a later row, and
    # an unsigned subtraction wraps to ~4e9 instead of going negative, which
    # then passes a `< n_units` test only by luck.
    left = idx.astype(np.int64) - row[r].astype(np.int64)
    ok = (left >= 0) & (left < n_units)
    return (left[ok].astype(np.uint32), r[ok], b[idx[ok]])


def _selfcheck():
    import os
    HERE = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
    sys.path.insert(0, HERE)
    import vb_vin as V
    import vb_listen as L
    for voice, expect in (("tom", 1_621_241), ("jill", None)):
        d = L.VOICES.get(voice)
        if d is None:
            continue
        r = V.Riff(V.read_encoded(d / f"{voice}.vin"))
        ver, ud = V.unit_version(r)
        n_units = len(ud) // V.UNIT_LAYOUT[ver]["size"]
        n_rows, n_cells, rows, cells = decode_hash(r.get(b"hash"))
        lt, rt, ct = extract_pairs(n_rows, n_cells, rows, cells, n_units)
        f = ct.view("<f4").astype(float)
        tag = ""
        if expect is not None:
            tag = ("  ✅ matches vb_hash_pack's verify count"
                   if lt.size == expect
                   else f"  ⛔ EXPECTED {expect:,}")
        print(f"{voice:<6s} rows {n_rows:,} cells {n_cells:,} "
              f"pairs {lt.size:,}  cost median {np.median(f):.3f}{tag}")
    return 0


if __name__ == "__main__":
    sys.exit(_selfcheck())
