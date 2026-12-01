#!/usr/bin/env python3
"""Measure the pair space the DP can ACTUALLY request, from its own pools.

`vb_hash_cost.c` derives candidate lefts from each unit's own recorded
triphone. `vb_hash_why.py` showed that rule misses 31% of real joins outright,
so it is the wrong space -- not merely a truncated one. The right space is not
a guess: a join can only ever be (someone from slot i's pool -> someone from
slot i+1's pool), and `SPFY_UID_DUMP` emits a `cands` record per slot listing
exactly that pool.

⚠ THIS TOOL USED TO HANG. The first version built the cross product with a
Python double loop, no estimate and no progress, and sat for ten minutes
producing nothing. Pools run to thousands of candidates, so one slot pair can
be millions of pairs and a sentence is over a hundred slot pairs -- billions of
set insertions, which is not slow, it is infeasible. That is the whole point of
estimating the operation count BEFORE the run rather than discovering it.

So: pool sizes are collected first (cheap), the exact op count is printed, and
the cross product runs only if it fits under --max-ops. The counting itself is
vectorised -- pairs are encoded as one int64 and deduplicated with np.unique --
and progress is reported per line.

    python vb_hash_pool.py jillrt --n 40          # estimate then measure
    python vb_hash_pool.py jillrt --n 200 --estimate-only
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import BUILD, DATA  # noqa: E402
import vb_vin as V  # noqa: E402
import vb_listen as L  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

SYNTH = BUILD / "src" / "cli" / "spfy_synth.exe"


def dump_for(voice, text):
    """[(phrase, slot, uids)] -- the pool the DP was given, per slot."""
    d = L.VOICES[voice]
    fd, dump = tempfile.mkstemp(suffix=".ndjson", prefix="vb_pool_")
    os.close(fd)
    fd, wav = tempfile.mkstemp(suffix=".wav", prefix="vb_pool_")
    os.close(fd)
    env = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    env["SPFY_UID_DUMP"] = dump
    try:
        p = subprocess.run(
            [str(SYNTH), str(d / f"{voice}.vin"), str(d / f"{voice}8.vdb"),
             str(d / f"{voice}.vcf"), text, wav],
            capture_output=True, text=True, env=env, timeout=300)
        if p.returncode != 0:
            return []
        out = []
        with open(dump, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if '"cands"' not in line:
                    continue
                try:
                    j = json.loads(line)
                except ValueError:
                    continue
                if j.get("t") == "cands" and j.get("uids"):
                    out.append((j["phrase"], j["slot"],
                                np.array(j["uids"], dtype=np.int64)))
        out.sort(key=lambda x: (x[0], x[1]))
        return out
    finally:
        for q in (dump, wav):
            try:
                os.unlink(q)
            except OSError:
                pass


def n_units_of(voice):
    d = L.VOICES[voice]
    r = V.Riff(V.read_encoded(d / f"{voice}.vin"))
    ver, data = V.unit_version(r)
    return len(data) // V.UNIT_LAYOUT[ver]["size"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("voice", nargs="?", default="jillrt")
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--workers", type=int, default=min(20, os.cpu_count() or 4))
    ap.add_argument("--max-ops", type=float, default=3e8,
                    help="refuse the cross product above this many pairs")
    ap.add_argument("--estimate-only", action="store_true")
    a = ap.parse_args()

    rows = json.loads(
        (DATA / "vb_corpus.json").read_text(encoding="utf-8"))["rows"]
    sel = set(json.loads(
        (DATA / "vb_selection.json").read_text(encoding="utf-8"))["ids"])
    held = [x for x in rows
            if x["source"] == "existing" and x["id"] not in sel
            and 6 <= len(x["text"].split()) <= 22]
    rnd = __import__("random").Random(4242)
    texts = [x["text"] for x in rnd.sample(held, min(a.n, len(held)))]
    print(f"{a.voice}: {len(texts)} lines, collecting pools ...")

    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        alld = list(ex.map(lambda t: dump_for(a.voice, t), texts))
    alld = [d for d in alld if d]
    if not alld:
        print("no cands records", file=sys.stderr)
        return 1

    # --- ESTIMATE FIRST. This is the step whose absence caused the hang. ---
    sizes, ops = [], 0
    for dmp in alld:
        for _p, _s, u in dmp:
            sizes.append(u.size)
        for i in range(1, len(dmp)):
            if dmp[i - 1][0] != dmp[i][0]:
                continue
            ops += int(dmp[i - 1][2].size) * int(dmp[i][2].size)
    s = np.array(sizes)
    print(f"  pool size per slot: median {np.median(s):,.0f}  "
          f"p90 {np.percentile(s,90):,.0f}  max {s.max():,}  "
          f"({s.size:,} slots)")
    print(f"  cross-product pairs over {len(alld)} lines: {ops:,}")
    per_line = ops / max(len(alld), 1)
    print(f"  ~{per_line:,.0f} per line  ->  13,284 product lines would need "
          f"~{per_line*13284:,.0f}")
    if a.estimate_only:
        return 0
    if ops > a.max_ops:
        print(f"\n  ⛔ {ops:,} exceeds --max-ops {a.max_ops:,.0f}. NOT running "
              f"it.\n     This is the answer, not a limitation: a whitelist "
              f"built from full\n     adjacent pools does not fit. The pool "
              f"must be narrowed (by cost or\n     by rank) before it can be "
              f"a pair space.", file=sys.stderr)
        return 2

    n_units = n_units_of(a.voice)
    keys = []
    done = 0
    for dmp in alld:
        for i in range(1, len(dmp)):
            if dmp[i - 1][0] != dmp[i][0]:
                continue
            lu, ru = dmp[i - 1][2], dmp[i][2]
            k = (lu[:, None] * n_units + ru[None, :]).ravel()
            keys.append(k)
        done += 1
        if done % max(1, len(alld) // 10) == 0:
            keys = [np.unique(np.concatenate(keys))] if keys else []
            print(f"    {done}/{len(alld)} lines, "
                  f"{keys[0].size if keys else 0:,} distinct so far")
    allk = np.unique(np.concatenate(keys)) if keys else np.array([])
    print(f"\n  {allk.size:,} DISTINCT pairs "
          f"({allk.size/max(n_units,1):.1f} per unit; "
          f"vendor jill ships 10.1)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
