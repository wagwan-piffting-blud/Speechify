#!/usr/bin/env python3
"""The pools that SURVIVE the target-cost prune -- the DP's real search space.

⭐⭐ THE PRSL POOL IS NOT THE CANDIDATE LIST. Before the Viterbi sees a slot,
spfy_synth.c prunes it TWICE, both times on target cost alone and both times
before any join cost exists:

    4032  running-min early exit: a candidate costing more than
          (best_so_far + HALFPHONE_CAND_PRUNE_THRESH) is set to the 10000.0f
          sentinel, and the bound TIGHTENS IN POOL ORDER
    4082  histogram prune, then a hard cap at HALFPHONE_CAND_MAX_UNITS
          (50 unless the VCF says otherwise)

So a prsl group of 8,767 is not 8,767 options: it is however many sit within
~0.8 of the best, at most 50. Costing the acoustically-best pairs over the WHOLE
group therefore prices units the DP never sees. Measured on crsmara2fa3, of the
free-choice misses that had a whitelisted option available, 40% of those options
involved a unit priced at the 10000 sentinel and another 28% were not in the
DAG candidate list at all -- the whitelist was aimed at the wrong set.

`SPFY_TC_DUMP` emits the pool WITH its target costs, after the early exit. The
survivors are what a whitelist has to cover.

⚠ TARGET COST IS TEXT-DEPENDENT, so unlike `vb_poolenum.py` this cannot be
enumerated from the VIN -- it has to be harvested, and the harvest text decides
the coverage. That is exactly why a whitelist harvested from weather lines
misses 60% of the splices in general prose.

    py vb_poolsurv.py crsmara2s --texts /home/wags/ctmp/harvest.txt --out pools.bin
"""
import argparse
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import DATA, SCRATCH, SYNTH_EXE   # noqa: E402
import vb_listen as L                        # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

FORBIDDEN = 10000.0
RE_TC = re.compile(r'\{"tc_dump":1,"hp":(\d+),')


def survivors(voice, text, hp_max):
    """[(phrase, hp, [uid...])] -- the candidates the DP could actually use.

    ⚠ tc_dump carries no phrase id. `hp` restarts at 0 for each phrase, so a
    DECREASE in hp is the phrase boundary; that is the only marker there is.
    """
    d = L.VOICES[voice]
    fd, wav = tempfile.mkstemp(suffix=".wav", prefix="vb_srv_")
    os.close(fd)
    env = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    env["SPFY_TC_DUMP"] = "1"
    try:
        p = subprocess.run(
            [str(SYNTH_EXE), str(d / f"{voice}.vin"), str(d / f"{voice}8.vdb"),
             str(d / f"{voice}.vcf"), text, wav],
            capture_output=True, env=env, timeout=900)
        if p.returncode != 0:
            return []
        out, phrase, last_hp = [], 0, -1
        for line in p.stderr.decode("utf-8", "replace").splitlines():
            if '"tc_dump"' not in line:
                continue
            try:
                j = json.loads(line)
            except ValueError:
                continue
            hp = j["hp"]
            if hp <= last_hp:
                phrase += 1
            last_hp = hp
            uids = j.get("uids") or []
            tc = j.get("tc") or []
            if not uids or len(uids) != len(tc):
                continue
            live = [(c, u) for c, u in zip(tc, uids) if c < FORBIDDEN]
            if not live:
                continue
            live.sort()
            out.append((phrase, hp,
                        np.array([u for _c, u in live[:hp_max]],
                                 dtype=np.int64)))
        return out
    finally:
        try:
            os.unlink(wav)
        except OSError:
            pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("voice", nargs="?", default="crsmara2s")
    ap.add_argument("--texts", default=None,
                    help="one line per utterance; default is the weather "
                         "build corpus, which is what left us weather-shaped")
    ap.add_argument("--n", type=int, default=0, help="0 = all")
    ap.add_argument("--hp-max", type=int, default=50)
    ap.add_argument("--out", default=None)
    ap.add_argument("--workers", type=int,
                    default=min(24, os.cpu_count() or 4))
    a = ap.parse_args()
    out = a.out or str(SCRATCH / f"{a.voice}_surv.bin")

    if a.texts:
        texts = [x.strip() for x in open(a.texts, encoding="utf-8")
                 if x.strip()]
    else:
        rows = json.loads(
            (DATA / "vb_corpus.json").read_text(encoding="utf-8"))["rows"]
        texts = [x["text"] for x in rows
                 if 6 <= len(x["text"].split()) <= 25][:400]
    if a.n:
        texts = texts[:a.n]
    print(f"{a.voice}: harvesting SURVIVING pools from {len(texts):,} lines "
          f"(cap {a.hp_max})")

    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        alld = list(ex.map(lambda t: survivors(a.voice, t, a.hp_max), texts))
    alld = [d for d in alld if d]
    if not alld:
        print("no tc_dump records", file=sys.stderr)
        return 1

    pools, index, adj = [], {}, set()
    n_slot = 0
    for dmp in alld:
        ids = []
        for ph, _hp, u in dmp:
            n_slot += 1
            k = index.get(u.tobytes())
            if k is None:
                k = len(pools)
                index[u.tobytes()] = k
                pools.append(u)
            ids.append((ph, k))
        for i in range(1, len(ids)):
            if ids[i - 1][0] != ids[i][0]:
                continue
            adj.add((ids[i - 1][1], ids[i][1]))

    sizes = np.array([p.size for p in pools])
    ops = sum(int(pools[l].size) * int(pools[r].size) for l, r in adj)
    inv = sum(int(pools[r].size) for _l, r in adj)
    print(f"  {n_slot:,} slots -> {len(pools):,} DISTINCT surviving pools "
          f"(median {np.median(sizes):,.0f}, max {sizes.max():,})")
    print(f"  {len(adj):,} distinct adjacencies")
    print(f"  cross product for C: {ops:,} evaluations "
          f"({inv:,} inverted entries)")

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
