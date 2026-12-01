"""Units whose [local_pos, local_pos + dur) runs past their recording's stored audio in an 8 kHz VDB -- the vendor's
"File end is beyond the speech DB end" (CRITICAL 8007), which aborts the whole concatenation.
  python vdb_overrun.py VIN VDB8 [FILE_NAME ...]   (names: also list every unit in those recordings)"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, "/home/wags/Documents/Speechify/reveng/spfy4/tools")
sys.path.insert(0, "/home/wags/Documents/Speechify/spfy/tools")
import vin_units  # noqa: E402
from gen_pitchmarks_real import load_vdb  # noqa: E402

vin_units.CACHE = Path("/home/wags/ctmp/spfy_vdb_cache_tools")
SPMS = 8


def main():
    units, names = vin_units.load_units(sys.argv[1])
    _, _, _, recs = load_vdb(Path(sys.argv[2]))
    size = np.array([recs.get(nm, (0, -1))[1] if nm else -1 for nm in names], dtype=np.int64)
    fi = units["file_idx"].astype(np.int64)
    have = (fi < len(size)) & (size[np.minimum(fi, len(size) - 1)] >= 0)
    beg = units["local_pos"].astype(np.int64) * SPMS
    end = (units["local_pos"].astype(np.int64) + units["dur_like"].astype(np.int64)) * SPMS
    cap = np.where(have, size[np.minimum(fi, len(size) - 1)], 0)
    bad = np.nonzero(have & (end > cap))[0]
    print(f"{len(units)} units, {len(recs)} VDB records, {int((~have).sum())} units with no record")
    print(f"{len(bad)} units end past their record:")
    for u in bad[:60]:
        f = int(fi[u])
        print(f"  uid {u:7d}  {names[f]:28s} start {beg[u]:6d}  end {end[u]:6d}  stored {cap[u]:6d}  over {end[u] - cap[u]}")
    for nm in sys.argv[3:]:
        f = names.index(nm)
        us = np.nonzero(fi == f)[0]
        print(f"{nm}: file_idx {f}, stored {size[f]} samples, {len(us)} units")
        for u in us[np.argsort(beg[us])]:
            print(f"  uid {u:7d}  start {beg[u]:6d}  dur {units['dur_like'][u] * SPMS:6d}  end {end[u]:6d}"
                  f"{'  <== over' if end[u] > size[f] else ''}")


if __name__ == "__main__":
    main()
