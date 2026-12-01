#!/usr/bin/env python3
"""Harvest the DP's real preselection pools for vb_hash_cost's --pools mode.

A join can only ever be (someone from slot i's pool -> someone from slot i+1's
pool), so those pools ARE the pair space the whitelist has to cover. The
triphone bucket vb_hash_cost uses by default is a different space: 31.4% of the
joins the DP actually requests have a left unit that is not in the bucket at
all, which no KBEST can fix.

Pools repeat heavily across text because they are determined by context, so
both the pools and the adjacencies are deduplicated here -- that is what makes
the C side affordable. The counting itself stays in Python because it is one
pass over records; the CROSS PRODUCT is what goes to C.

Writes 'VBPL', u32 n_pools, {u32 n, u32 uids[n]}*, u32 n_adj, {u32 L, u32 R}*

    python vb_poolcap.py jillrt --n 400 --out /home/wags/ctmp/jillrt_pools.bin
"""
import argparse
import json
import os
import struct
import sys
from concurrent.futures import ThreadPoolExecutor

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import DATA, SCRATCH  # noqa: E402
from vb_hash_pool import dump_for  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("voice", nargs="?", default="jillrt")
    ap.add_argument("--n", type=int, default=400)
    ap.add_argument("--out", default=None)
    ap.add_argument("--workers", type=int, default=min(24, os.cpu_count() or 4))
    ap.add_argument("--build-set", action="store_true",
                    help="use the lines the voice was BUILT from as well as "
                         "held-out ones; the whitelist is not a test set")
    a = ap.parse_args()

    out = a.out or str(SCRATCH / f"{a.voice}_pools.bin")
    rows = json.loads(
        (DATA / "vb_corpus.json").read_text(encoding="utf-8"))["rows"]
    sel = set(json.loads(
        (DATA / "vb_selection.json").read_text(encoding="utf-8"))["ids"])
    pool_src = [x for x in rows
                if 6 <= len(x["text"].split()) <= 25
                and (a.build_set or x["id"] not in sel)]
    rnd = __import__("random").Random(17)
    texts = [x["text"] for x in rnd.sample(pool_src, min(a.n, len(pool_src)))]
    print(f"{a.voice}: harvesting pools from {len(texts):,} lines")

    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        alld = list(ex.map(lambda t: dump_for(a.voice, t), texts))
    alld = [d for d in alld if d]
    if not alld:
        print("no cands records", file=sys.stderr)
        return 1

    pools, index = [], {}
    adj = set()
    n_slot = 0
    for dmp in alld:
        ids = []
        for _p, _s, u in dmp:
            n_slot += 1
            key = u.tobytes()
            k = index.get(key)
            if k is None:
                k = len(pools)
                index[key] = k
                pools.append(u)
            ids.append((_p, k))
        for i in range(1, len(ids)):
            if ids[i - 1][0] != ids[i][0]:
                continue            # phrase boundary is not a join
            adj.add((ids[i - 1][1], ids[i][1]))

    sizes = np.array([p.size for p in pools])
    ops = sum(int(pools[l].size) * int(pools[r].size) for l, r in adj)
    print(f"  {n_slot:,} slots -> {len(pools):,} DISTINCT pools "
          f"(median {np.median(sizes):,.0f}, max {sizes.max():,})")
    print(f"  {len(adj):,} distinct adjacencies")
    print(f"  cross product for C: {ops:,} evaluations")

    with open(out, "wb") as f:
        f.write(b"VBPL")
        f.write(struct.pack("<I", len(pools)))
        for p in pools:
            f.write(struct.pack("<I", p.size))
            f.write(p.astype("<u4").tobytes())
        f.write(struct.pack("<I", len(adj)))
        for l, r in sorted(adj):
            f.write(struct.pack("<II", l, r))
    print(f"  wrote {out} ({os.path.getsize(out):,} B)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
