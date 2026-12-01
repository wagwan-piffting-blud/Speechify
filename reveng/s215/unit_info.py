"""What a unit is: its sound, which half, its recording, whether it continues the unit before it, its recorded
neighbours (two sounds either side), pitch bytes and length.
  source tom_env.sh; python unit_info.py 158790-158802 99202 166634-166641"""
import sys

import numpy as np

sys.path.insert(0, "/home/wags/Documents/Speechify/reveng/spfy4/tools/voicebuild")
import vb_vin as V  # noqa: E402

from offer_probe import unit_phone_names  # noqa: E402
from prsl_audit import own_keys  # noqa: E402
from rank_fit import Voice  # noqa: E402
from tom_choice import VD  # noqa: E402


def main():
    vo = Voice(VD)
    names = unit_phone_names(VD)
    _, half = own_keys(vo)
    r = V.Riff(V.read_encoded(next(VD.glob("*.vin"))))
    ver, data = V.unit_version(r)
    stride = V.UNIT_LAYOUT[ver]["size"]
    off = {name: o for name, o, _ in V.UNIT_FIELDS[ver]}["phone_ctx"]
    ctx = np.frombuffer(data, np.uint8, vo.n * stride).reshape(vo.n, stride)[:, off:off + 4]
    same_prev = np.r_[False, vo.file_idx[1:] == vo.file_idx[:-1]]
    for a in sys.argv[1:]:
        lo, hi = (int(x) for x in a.split("-")) if "-" in a else (int(a), int(a))
        for u in range(lo, hi + 1):
            c = [names.get(int(x), "?") for x in ctx[u]]
            print(f"{u:7d}  {names.get(int(vo.phone_center[u]), '?'):4} half {int(half[u]):2d}  rec {int(vo.file_idx[u]):6d}  "
                  f"{'continues' if same_prev[u] and vo.flag_b[u] else 'STARTS   '}  recorded between {c[0]:>4} {c[1]:>4} _ {c[2]:<4} {c[3]:<4}  "
                  f"pitch {int(vo.f0_start[u]):3d} {int(vo.f0_mid[u]):3d} {int(vo.f0_end[u]):3d}  len {int(vo.dur_like[u]):4d}  flag {int(vo.context_cost[u] > 0)}")
        print()


if __name__ == "__main__":
    main()
