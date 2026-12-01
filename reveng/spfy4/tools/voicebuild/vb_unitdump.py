#!/usr/bin/env python3
"""Print one recording's units beside its .fe and TextGrid. Read the bug.

The chain is now narrowed: the engine selects units whose stored phone_center
matches what the front end asked for (98.7%), yet the audio says other words.
That can only mean the stored triple (phone_center, local_pos, dur_like) is
internally inconsistent -- the label does not describe the audio at that
position. This shows the three sources side by side for a single recording so
the disagreement is visible rather than inferred.

⚠ `vb_addrcheck` cannot see this. The VDB data IS the concatenated renders, so
comparing VDB[indx[fi] + x] against render[x] holds for every x by
construction; it tested the indx offsets and nothing about local_pos.

    python vb_unitdump.py jillrt --rec 0
    python vb_unitdump.py jillrt --stem exi000123
"""
import argparse
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import REPO  # noqa: E402
import vb_vin as V  # noqa: E402
import vb_prsl as P  # noqa: E402
import vb_fe  # noqa: E402
import vb_listen as L  # noqa: E402
from vb_addrcheck import read_indx  # noqa: E402
from vb_build1 import phone_tier, SILENCE  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("voice", nargs="?", default="jillrt")
    ap.add_argument("--rec", type=int, default=0)
    ap.add_argument("--stem", default=None)
    ap.add_argument("--limit", type=int, default=48)
    a = ap.parse_args()

    d = L.VOICES[a.voice]
    root = REPO / "reveng" / "en-US" / a.voice / "output"
    wdir, gdir = root / "render", root / "render_tg"

    vin = V.Riff(V.read_encoded(d / f"{a.voice}.vin"))
    vdb = V.Riff(V.read_encoded(d / f"{a.voice}8.vdb"))
    ver, udata = V.unit_version(vin)
    stride = V.UNIT_LAYOUT[ver]["size"]
    n = len(udata) // stride
    raw = np.frombuffer(udata, dtype=np.uint8,
                        count=n * stride).reshape(n, stride)
    off = dict((f[0], f[1]) for f in V.UNIT_FIELDS[ver])
    fi = raw[:, off["file_idx"]].astype(np.int64) \
        | (raw[:, off["file_idx"] + 1].astype(np.int64) << 8)
    lp = raw[:, off["local_pos"]].astype(np.int64) \
        | (raw[:, off["local_pos"] + 1].astype(np.int64) << 8)
    dl = raw[:, off["dur_like"]].astype(np.int64) \
        | (raw[:, off["dur_like"] + 1].astype(np.int64) << 8)
    pc = raw[:, off["phone_center"]].astype(np.int64)

    indx = read_indx(vdb)
    names = [nm for _o, nm in indx[:-1]]
    if a.stem:
        if a.stem not in names:
            print(f"no such recording: {a.stem}", file=sys.stderr)
            return 1
        rec = names.index(a.stem)
    else:
        rec = a.rec
    stem = names[rec]
    print(f"{a.voice} recording {rec}: {stem}")

    l2f = P.labl_to_feat(vin)
    # feat id -> name, via the voice's own phone list.
    try:
        pnames = P.feat_phones(vin)
    except AttributeError:
        pnames = None

    fe_path = wdir / f"{stem}.fe"
    fe = []
    if fe_path.is_file():
        fe = [p for p in vb_fe.parse_block(
            fe_path.read_text(encoding="utf-8", errors="replace"),
            keep_pau=True) if p is not vb_fe.BREAK]
    tg = []
    tgp = gdir / f"{stem}.TextGrid"
    if tgp.is_file():
        tg = [(s, e, "pau" if lab.strip().lower() in SILENCE else lab)
              for s, e, lab in phone_tier(tgp)]

    print(f"  .fe phones      {len(fe):4d}  {' '.join(fe[:24])}")
    print(f"  TextGrid phones {len(tg):4d}  "
          f"{' '.join(l for _s, _e, l in tg[:24])}")

    us = np.flatnonzero(fi == rec)
    print(f"  units           {len(us):4d}\n")
    print(f"  {'uid':>8s} {'side':>4s} {'labl':>4s} {'feat':>4s} "
          f"{'phone':>6s} {'lp_ms':>7s} {'dur':>5s} {'end':>7s}   "
          f"TextGrid phone at lp")
    for k, u in enumerate(us[:a.limit]):
        f = l2f.get(int(pc[u]), int(pc[u]))
        nm = pnames[f] if pnames and f < len(pnames) else "?"
        t = int(lp[u]) / 1000.0
        at = next((l for s, e, l in tg if s <= t < e), "-")
        print(f"  {u:8d} {u & 1:4d} {int(pc[u]):4d} {f:4d} {nm:>6s} "
              f"{int(lp[u]):7d} {int(dl[u]):5d} "
              f"{int(lp[u])+int(dl[u]):7d}   {at}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
