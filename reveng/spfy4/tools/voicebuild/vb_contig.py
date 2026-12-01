#!/usr/bin/env python3
"""Are consecutive units in a recording CONTIGUOUS in local_pos? The gap test.

`uid_dump_emit` shows the engine emits a contiguous RUN as one block: it reads
from `lp_first` and places each unit at `(local_pos - lp_first) * sps`. It
never re-seeks per unit. So the DP's model of a run -- "units uid..uid+k, total
duration sum(dur_like)" -- is only true if those units TILE their recording
with no gaps.

`vb_build1` can leave gaps. A phone dropped by `align()` or by the unknown-
phone check (`n_skip_phone`) removes its units but not its AUDIO, and the
surviving neighbours stay uid-contiguous. The engine then plays the dropped
phone's samples as part of the run: fluent audio containing content nobody
selected, growing with run length -- which is what a long run degenerating
into unrelated speech sounds like.

Vendor Jill is the control: her units must tile exactly.

    python vb_contig.py --voices jill,jillrt
"""
import argparse
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

import vb_vin as V  # noqa: E402
import vb_listen as L  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voices", default="jill,jillrt")
    a = ap.parse_args()

    for name in [s.strip() for s in a.voices.split(",") if s.strip()]:
        d = L.VOICES[name]
        vin = V.Riff(V.read_encoded(d / f"{name}.vin"))
        ver, udata = V.unit_version(vin)
        lay = V.UNIT_LAYOUT[ver]
        stride = lay["size"]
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
        fb = raw[:, off["flag_b"]].astype(np.int64)

        # Pairs the engine will treat as a free, same-recording continuation.
        i = np.arange(n - 1)
        same = (fi[i] == fi[i + 1]) & (fb[i + 1] != 0)
        gap = lp[i + 1] - (lp[i] + dl[i])
        g = gap[same]
        print(f"\n=== {name} ===  {n:,} units, "
              f"{int(same.sum()):,} same-recording continuations")
        exact = int(np.sum(g == 0))
        print(f"  tile EXACTLY (lp+dur == next lp): {exact:,} "
              f"({100.0*exact/max(g.size,1):.2f}%)")
        for lo, hi, lbl in ((1, 5, "1-4 ms"), (5, 20, "5-19 ms"),
                            (20, 100, "20-99 ms"), (100, 10**9, ">=100 ms")):
            k = int(np.sum((g >= lo) & (g < hi)))
            if k:
                print(f"    GAP  {lbl:<10s} {k:8,d} "
                      f"({100.0*k/max(g.size,1):5.2f}%)")
        neg = int(np.sum(g < 0))
        if neg:
            print(f"    OVERLAP (negative)   {neg:8,d} "
                  f"({100.0*neg/max(g.size,1):5.2f}%)")
        if g.size:
            tot_gap = int(g[g > 0].sum())
            print(f"  total un-modelled audio inside runs: {tot_gap:,} ms "
                  f"({tot_gap/1000.0/60.0:.1f} min)")
            print(f"  gap when nonzero: median {np.median(g[g>0]) if (g>0).any() else 0:.0f} ms"
                  f"  p90 {np.percentile(g[g>0],90) if (g>0).any() else 0:.0f} ms"
                  f"  max {g.max():,} ms")

        # How much extra audio does a run of length k drag in, on average?
        if (g > 0).any():
            per = float(g[g > 0].mean()) * float((g > 0).mean())
            print(f"  expected extra audio per continuation: {per:.1f} ms "
                  f"-> a 38-unit run drags in ~{per*37:,.0f} ms")
    return 0


if __name__ == "__main__":
    sys.exit(main())
