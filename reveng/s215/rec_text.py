"""The sounds of whole recordings as the voice holds them, one line per recording. A hole (units dropped from the
recording) prints as  [.. a b | c d ..]  = the two sounds recorded after the last kept unit and before the next one.
  source tom_env.sh; python rec_text.py 7460-7475 [7467 ...]"""
import sys

import numpy as np

sys.path.insert(0, "/home/wags/Documents/Speechify/reveng/spfy4/tools/voicebuild")
import vb_vin as V  # noqa: E402

from offer_probe import unit_phone_names  # noqa: E402
from rank_fit import Voice  # noqa: E402
from tom_choice import VD  # noqa: E402


def load():
    vo = Voice(VD)
    names = unit_phone_names(VD)
    r = V.Riff(V.read_encoded(next(VD.glob("*.vin"))))
    ver, data = V.unit_version(r)
    stride = V.UNIT_LAYOUT[ver]["size"]
    off = {name: o for name, o, _ in V.UNIT_FIELDS[ver]}["phone_ctx"]
    ctx = np.frombuffer(data, np.uint8, vo.n * stride).reshape(vo.n, stride)[:, off:off + 4]
    return vo, names, ctx


def line(vo, names, ctx, rec):
    us = np.flatnonzero(vo.file_idx == rec)
    if not len(us):
        return None
    nm = lambda x: names.get(int(x), "?")  # noqa: E731
    out = [f"({nm(ctx[us[0], 0])} {nm(ctx[us[0], 1])})"]
    prev = None
    for u in us:
        if prev is not None and not (u == prev + 1 and vo.flag_b[u]):
            out.append(f"[.. {nm(ctx[prev, 2])} {nm(ctx[prev, 3])} | {nm(ctx[u, 0])} {nm(ctx[u, 1])} ..]")
        p = nm(vo.phone_center[u])
        if prev is None or u != prev + 1 or vo.phone_center[prev] != vo.phone_center[u] or not vo.flag_b[u]:
            out.append(p)
        prev = u
    out.append(f"({nm(ctx[us[-1], 2])} {nm(ctx[us[-1], 3])})")
    return f"{rec:5d} units {us[0]}-{us[-1]}: " + " ".join(out)


def main():
    vo, names, ctx = load()
    for a in sys.argv[1:]:
        lo, hi = (int(x) for x in a.split("-")) if "-" in a else (int(a), int(a))
        for rec in range(lo, hi + 1):
            s = line(vo, names, ctx, rec)
            print(s if s else f"{rec:5d} NOT IN THE VOICE")


if __name__ == "__main__":
    main()
