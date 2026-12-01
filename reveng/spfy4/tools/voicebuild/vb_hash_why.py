#!/usr/bin/env python3
"""For every join that MISSED, say WHY -- truncation or a too-narrow rule.

After the side-bit fix the whitelist covers 96% of requested transitions at
half-phone-class level but only ~60% of exact pairs. Two causes are possible
and they have opposite fixes, so raising KBEST before knowing which would be
optimising against the metric:

    TRUNCATED   left IS in the right unit's triphone bucket, but was not among
                the KBEST acoustically closest. Raising KBEST fixes it.
    OUT OF RULE left is not in the bucket at all. KBEST is irrelevant; the
                bucket rule does not describe what selection asks for.

Reads `<voice>.keys` and applies the same bucketing as vb_hash_cost.c, with
the side bit shifted out of every component.

    python vb_hash_why.py jillrt --n 40
"""
import argparse
import json
import os
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import DATA  # noqa: E402
import vb_vin as V  # noqa: E402
import vb_hash as H  # noqa: E402
import vb_listen as L  # noqa: E402
import vb_joins as J  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("voice", nargs="?", default="jillrt")
    ap.add_argument("--n", type=int, default=40)
    a = ap.parse_args()

    d = L.VOICES[a.voice]
    r = V.Riff(V.read_encoded(d / f"{a.voice}.vin"))
    ver, data = V.unit_version(r)
    n_units = len(data) // V.UNIT_LAYOUT[ver]["size"]

    keys = np.fromfile(d / f"{a.voice}.keys", dtype="<u4", count=n_units)
    if keys.size != n_units:
        print(f"keys file has {keys.size:,}, expected {n_units:,}",
              file=sys.stderr)
        return 1
    # Same bucketing as vb_hash_cost.c, side bit shifted out.
    bkey = ((keys // 100) % 100 >> 1) * 100 + ((keys % 100) >> 1)
    want = ((keys // 10000) >> 1) * 100 + (((keys // 100) % 100) >> 1)
    bsize = Counter(bkey.tolist())

    blob = r.get(b"hash")
    n_rows, n_cells, rows, cells = H.decode_hash(blob)
    left, right, _c = H.extract_pairs(n_rows, n_cells, rows, cells, n_units)
    hs = set(zip(left.tolist(), right.tolist()))

    rows_ = json.loads(
        (DATA / "vb_corpus.json").read_text(encoding="utf-8"))["rows"]
    sel = set(json.loads(
        (DATA / "vb_selection.json").read_text(encoding="utf-8"))["ids"])
    held = [x for x in rows_
            if x["source"] == "existing" and x["id"] not in sel
            and 6 <= len(x["text"].split()) <= 22]
    rnd = __import__("random").Random(4242)
    texts = [x["text"] for x in rnd.sample(held, min(a.n, len(held)))]
    with ThreadPoolExecutor(max_workers=20) as ex:
        allp = list(ex.map(lambda t: J.picks_for(a.voice, t), texts))

    asked = []
    for pk in allp:
        if not pk:
            continue
        for i in range(1, len(pk)):
            if pk[i - 1][0] != pk[i][0]:
                continue
            if pk[i][2] != pk[i - 1][2] + 1:
                asked.append((pk[i - 1][2], pk[i][2]))

    hit = trunc = outrule = 0
    tb = []
    for l, rr in asked:
        if (l, rr) in hs:
            hit += 1
        elif bkey[l] == want[rr]:
            trunc += 1
            tb.append(bsize[int(want[rr])])
        else:
            outrule += 1
    tot = max(len(asked), 1)
    print(f"{a.voice}: {len(asked):,} non-contiguous joins requested")
    print(f"  hit          {hit:6,d}  {100.0*hit/tot:5.1f}%")
    print(f"  TRUNCATED    {trunc:6,d}  {100.0*trunc/tot:5.1f}%   "
          f"(in bucket, outside KBEST)")
    print(f"  OUT OF RULE  {outrule:6,d}  {100.0*outrule/tot:5.1f}%   "
          f"(not in the bucket at all)")
    if tb:
        tb = np.array(tb)
        print(f"\n  bucket sizes for the truncated ones: median {np.median(tb):,.0f}"
              f"  p90 {np.percentile(tb,90):,.0f}  max {tb.max():,}")
        print("  KBEST needed to have kept them, if ranking were random:")
        for k in (12, 24, 48, 96, 192, 384):
            print(f"    KBEST {k:4d} -> would cover "
                  f"~{100.0*np.mean(np.minimum(k/np.maximum(tb,1),1.0)):5.1f}% "
                  f"of them")
    sz = np.array(sorted(bsize.values()))
    print(f"\n  bucket size over all units: median {np.median(sz):,.0f}  "
          f"p90 {np.percentile(sz,90):,.0f}  max {sz.max():,}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
