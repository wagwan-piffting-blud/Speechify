#!/usr/bin/env python3
r"""Simulate excluding recordings at build time, without rebuilding.

Dropping a recording from a build removes its units from the inventory, so the
selector can never reach them. Removing every uid of that recording from the
prsl groups has the same effect on SELECTION, which makes "would excluding this
recording fix the word?" a two-minute question instead of a multi-hour rebuild.

⚠ WHAT THIS DOES NOT SIMULATE. A real exclusion also shrinks the VDB, renumbers
uids, and rebuilds durt/f0tr/hash/ccos from a different unit population, so
target costs and tree splits move slightly. Selection here is a very close
proxy, not a byte-exact preview: use it to decide WHETHER to rebuild, then
rebuild to ship.

    py vb_excludesim.py --voice crstom2 --out-voice crstom2x \
                        --exclude psr_20041101200159_pil=PSRRIMPSR
    py vb_excludesim.py --voice crstom2 --list-sources 152280,204818,58022

SPDX-License-Identifier: GPL-3.0-or-later
"""
import argparse
import os
import shutil
import struct
import sys
from pathlib import Path

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

import vb_vin as V                                        # noqa: E402
import vb_listen as L                                     # noqa: E402
from vb_addrcheck import read_indx                        # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def groups(blob):
    n_g = struct.unpack_from("<I", blob, 0)[0]
    out, p = [], 4
    for _ in range(n_g):
        n, key = struct.unpack_from("<II", blob, p)
        p += 8
        out.append((key, n - 1, p))
        p += (n - 1) * 4
    return out


def unit_file_idx(vin):
    ver, ud = V.unit_version(vin)
    stride = V.UNIT_LAYOUT[ver]["size"]
    off = dict((f[0], f[1]) for f in V.UNIT_FIELDS[ver])
    n = len(ud) // stride
    raw = np.frombuffer(ud, dtype=np.uint8, count=n * stride).reshape(n, stride)
    return (raw[:, off["file_idx"]].astype(np.int64)
            | (raw[:, off["file_idx"] + 1].astype(np.int64) << 8))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", default="crstom2")
    ap.add_argument("--out-voice")
    ap.add_argument("--exclude", action="append", default=[],
                    help="recording stem; repeatable")
    ap.add_argument("--list-sources",
                    help="comma-separated uids: print their recordings")
    a = ap.parse_args()

    d = L.VOICES[a.voice]
    vin = V.Riff(V.read_encoded(d / f"{a.voice}.vin"))
    vdb = V.Riff(V.read_encoded(d / f"{a.voice}8.vdb"))
    indx = read_indx(vdb)
    names = [s.split("~")[0] for _o, s in indx[:-1]]
    fi = unit_file_idx(vin)

    if a.list_sources:
        for u in [int(x) for x in a.list_sources.split(",")]:
            f = int(fi[u]) if 0 <= u < fi.size else -1
            print(f"  uid {u:>9,}  file_idx {f:>7d}  "
                  f"{names[f] if 0 <= f < len(names) else '?'}")
        return 0
    if not a.exclude:
        ap.error("need --exclude or --list-sources")

    by_name = {}
    for i, nm in enumerate(names):
        by_name.setdefault(nm, []).append(i)
    drop_f = set()
    for stem in a.exclude:
        hits = by_name.get(stem)
        if not hits:
            # ⚠ NAME THE MISSES. A stem that matches nothing silently produces
            # the UNFILTERED voice and every comparison then measures two
            # identical arms and calls the difference noise.
            print(f"  ⛔ not in this voice: {stem}", file=sys.stderr)
            return 1
        drop_f.update(hits)
        print(f"  {stem}: {len(hits)} chunk(s)")
    drop_u = set(int(u) for u in np.flatnonzero(np.isin(fi, list(drop_f))))
    print(f"  {len(drop_u):,} unit(s) of {fi.size:,} become unreachable "
          f"({100.0 * len(drop_u) / fi.size:.3f}%)")

    pr = vin.get(b"prsl")
    arr = np.frombuffer(pr, dtype="<u4")
    parts = [struct.pack("<I", len(groups(pr)))]
    n_hit = n_rm = n_empty = 0
    for key, n_c, off in groups(pr):
        c = arr[off // 4: off // 4 + n_c]
        keep = c[~np.isin(c, list(drop_u))] if n_c else c
        if keep.size != n_c:
            n_hit += 1
            n_rm += n_c - keep.size
        if keep.size == 0:
            n_empty += 1
        parts.append(struct.pack("<II", keep.size + 1, key))
        parts.append(keep.astype("<u4").tobytes())
    npr = b"".join(parts)
    print(f"  prsl: {n_rm:,} candidate slot(s) removed from {n_hit:,} group(s)"
          f"; {n_empty:,} group(s) now empty (the engine falls back)")

    out_voice = a.out_voice or (a.voice + "x")
    dst = Path(r"/home/wags/Documents/Speechify/reveng/en-US") / out_voice
    dst.mkdir(parents=True, exist_ok=True)
    for src_n, dst_n in ((f"{a.voice}8.vdb", f"{out_voice}8.vdb"),
                         (f"{a.voice}.vcf", f"{out_voice}.vcf")):
        if not (dst / dst_n).exists():
            shutil.copy2(d / src_n, dst / dst_n)
    vin.set(b"prsl", npr)
    V.write_encoded(dst / f"{out_voice}.vin", vin.to_bytes())
    print(f"  wrote {dst / (out_voice + '.vin')}  "
          f"(prsl {len(pr):,} -> {len(npr):,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
