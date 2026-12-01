"""Prune a VIN's join hash to the pairs whose two units are both kept, costs bit-identical, and repack it (row
displacement, first fit, biggest rows first). Layout (spfy usel/hash.c): RIFF sub-chunks head {u32 n_rows, u32
n_cells}, rows u32[n_rows], cell = u32 key[n_cells] then f32 cost[n_cells]; pair (L, R) lives at rows[R] + L iff
key == R. Vendor invariant kept: n_cells >= max(rows) + n_rows (SWIttsUSel reads before it checks the key). Empty
cells get key 0xFFFFFFFF.
  python hash_prune.py VIN_IN KEEP.npy VIN_OUT"""
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, r"/home/wags/Documents/Speechify/spfy/tools")
from gen_pitchmarks_real import load_vin_plain  # noqa: E402
from skin_bake import xor  # noqa: E402
from vin_transplant import riff_chunks  # noqa: E402

PACK = r"/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_hash_pack"


def sub_chunks(b):
    out, p = {}, 0
    while p + 8 <= len(b):
        f, n = b[p:p + 4], struct.unpack_from("<I", b, p + 4)[0]
        out[f] = b[p + 8:p + 8 + n]
        p += 8 + n + (n & 1)
    return out


def main():
    vin_in, keep_p, vin_out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    buf = load_vin_plain(vin_in)
    chunks = riff_chunks(buf)
    h = sub_chunks(dict((f.decode("latin-1"), p) for f, p in chunks)["hash"])
    n_rows, n_cells = struct.unpack_from("<II", h[b"head"], 0)
    rows = np.frombuffer(h[b"rows"], "<u4").astype(np.int64)
    key = np.frombuffer(h[b"cell"], "<u4", count=n_cells).astype(np.int64)
    cost = np.frombuffer(h[b"cell"], "<f4", count=n_cells, offset=4 * n_cells)
    keep = np.zeros(n_rows, bool)
    keep[np.load(keep_p)] = True
    i = np.arange(n_cells)
    valid = key < n_rows
    R = np.where(valid, key, 0)
    L = i - rows[R]
    valid &= (L >= 0) & (L < n_rows)
    print(f"hash: {n_rows} rows, {n_cells} cells, {valid.sum()} valid pairs", flush=True)
    valid &= keep[R] & keep[np.clip(L, 0, n_rows - 1)]
    R, L, C = R[valid], L[valid], cost[valid]
    print(f"kept pairs (both units kept): {len(R)}", flush=True)
    rec = np.zeros(len(R), dtype=[("r", "<u4"), ("l", "<u4"), ("c", "<f4")])
    rec["r"], rec["l"], rec["c"] = R, L, C
    with tempfile.TemporaryDirectory() as td:
        pairs, packed = Path(td) / "pairs.bin", Path(td) / "hash.bin"
        rec.tofile(pairs)
        t0 = time.time()
        r = subprocess.run([PACK, str(pairs), str(n_rows), str(packed)], capture_output=True, text=True, timeout=600)
        print(f"spfy_hash_pack ({time.time() - t0:.0f} s): {r.stdout.strip()} {r.stderr.strip()}", flush=True)
        hb = packed.read_bytes()
    body = bytearray(buf[8:12])
    for fcc, payload in chunks:
        if fcc == b"hash":
            payload = bytes(hb)
        body += fcc + struct.pack("<I", len(payload)) + payload + (b"\0" if len(payload) & 1 else b"")
    vin_out.write_bytes(xor(b"RIFF" + struct.pack("<I", len(body)) + bytes(body)))
    print(f"hash {len(hb) / 1e6:.1f} MB; VIN {vin_out.stat().st_size / 1e6:.1f} MB", flush=True)


if __name__ == "__main__":
    main()
