"""Print a VDB's fmt chunk (tag, channels, rate, byte rate, block align, bits) and data size.
  python vdb_fmt.py VDB [VDB ...]"""
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from skin_bake import vdb_parts  # noqa: E402


def main():
    for p in sys.argv[1:]:
        buf, chunks, ents = vdb_parts(p)
        fmt = next(buf[o:o + s] for f, o, s in chunks if f == b"fmt ")
        data = next(s for f, o, s in chunks if f == b"data")
        tag, ch, sr, br, ba, bits = struct.unpack_from("<HHIIHH", fmt, 0)
        print(f"{Path(p).name}: tag {tag:#x} ch {ch} rate {sr} byterate {br} align {ba} bits {bits} "
              f"(fmt {len(fmt)} B, data {data / 1e6:.1f} MB, {len(ents)} entries)")


if __name__ == "__main__":
    main()
