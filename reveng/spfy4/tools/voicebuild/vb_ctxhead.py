#!/usr/bin/env python3
"""Dump the first and last N unit rows of a VIN, so the ctx convention at the
very ends of the table is read rather than inferred.

    py vb_ctxhead.py --voices jill,tom --n 14
"""
import argparse
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

import vb_vin as V      # noqa: E402
import vb_listen as L   # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voices", default="jill,tom")
    ap.add_argument("--n", type=int, default=14)
    a = ap.parse_args()

    for spec in a.voices.split(","):
        spec = spec.strip()
        if "=" in spec:
            voice, path = spec.split("=", 1)
        else:
            voice, path = spec, None
        p = path if path else (L.VOICES[voice] / f"{voice}.vin")
        riff = V.Riff(V.read_encoded(p))
        ver, ud = V.unit_version(riff)
        stride = V.UNIT_LAYOUT[ver]["size"]
        n = len(ud) // stride
        raw = np.frombuffer(ud, dtype=np.uint8,
                            count=n * stride).reshape(n, stride)
        off = dict((f[0], f[1]) for f in V.UNIT_FIELDS[ver])
        ctx = raw[:, off["phone_ctx"]:off["phone_ctx"] + 4].astype(int)
        pc = raw[:, off["phone_center"]].astype(int)
        fh = raw[:, off["is_first_half"]].astype(int)
        fb = (raw[:, off["flag_b"]].astype(int)
              if "flag_b" in off else np.zeros(n, int))
        fi = (raw[:, off["file_idx"]].astype(int)
              | (raw[:, off["file_idx"] + 1].astype(int) << 8))
        lp = (raw[:, off["local_pos"]].astype(int)
              | (raw[:, off["local_pos"] + 1].astype(int) << 8))
        dl = (raw[:, off["dur_like"]].astype(int)
              | (raw[:, off["dur_like"] + 1].astype(int) << 8))
        print(f"=== {voice}  v{ver}  {n} units ===")
        hdr = "   uid  pc  fh fb   ctx[-2,-1,+1,+2]      file   pos   dur"
        for lo, hi in ((0, a.n), (n - a.n, n)):
            print(hdr)
            for u in range(max(0, lo), min(n, hi)):
                print(f"  {u:6d} {pc[u]:3d}  {fh[u]:2d} {fb[u]:2d}   "
                      f"{list(ctx[u])!s:22s} {fi[u]:5d} {lp[u]:5d} {dl[u]:5d}")
            print("   ...")
        print()


if __name__ == "__main__":
    main()
