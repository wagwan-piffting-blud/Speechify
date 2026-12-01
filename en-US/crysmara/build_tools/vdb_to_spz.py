"""Re-encode a linear PCM16 VDB as SPZ (our lossless coder, fmt tag 0x535A, spfy-only), the same layout mara_cut2.py
writes: indx keeps the PCM byte offsets, data = "SPZ1" + count + total + (offset, length) table + per-entry blobs.
Every entry is decoded back and compared before the file is written (lossless or nothing).
  python vdb_to_spz.py IN16.vdb OUT.vdb"""
import struct
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mara_cut import TAG_SPZ  # noqa: E402
from mara_cut2 import spz_job, write_vdb  # noqa: E402
from skin_bake import vdb_parts  # noqa: E402
from spz import decode_entry  # noqa: E402


def check(a):
    k, blob, x = a
    y = decode_entry(blob)
    return k, len(y) == len(x) and bool(np.array_equal(np.asarray(y, dtype="<i2"), x))


def main():
    src, dst = Path(sys.argv[1]), Path(sys.argv[2])
    buf, chunks, ents = vdb_parts(src)
    fmt = next(buf[o:o + s] for f, o, s in chunks if f == b"fmt ")
    if struct.unpack_from("<H", fmt, 0)[0] != 1:
        sys.exit(f"{src}: not linear PCM")
    d = next(o for f, o, s in chunks if f == b"data")
    names = [nm.encode("latin-1") for _, nm in ents[:-1]]
    raw = [bytes(buf[d + ents[i][0]:d + ents[i + 1][0]]) for i in range(len(ents) - 1)]
    pcm = [np.frombuffer(b, dtype="<i2") for b in raw]
    with ProcessPoolExecutor(22) as ex:
        coded = dict(ex.map(spz_job, list(enumerate(pcm)), chunksize=32))
        blobs = [coded[k] for k in range(len(pcm))]
        bad = [k for k, ok in ex.map(check, [(k, blobs[k], pcm[k]) for k in range(len(pcm))], chunksize=32) if not ok]
    if bad:
        sys.exit(f"{len(bad)} entries do not round-trip (first {names[bad[0]]!r}); nothing written")
    tab, o = bytearray(), 0
    for blob in blobs:
        tab += struct.pack("<II", o, len(blob))
        o += len(blob)
    tot = sum(len(b) for b in raw)
    spzdata = b"SPZ1" + struct.pack("<II", len(blobs), tot) + bytes(tab) + b"".join(blobs)
    write_vdb(dst, chunks, buf, names, raw, fmt_payload=struct.pack("<H", TAG_SPZ) + fmt[2:], data_override=spzdata)
    print(f"{dst}: {len(blobs)} entries, all round-trip; {dst.stat().st_size / 1e6:.1f} MB "
          f"(from {src.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
