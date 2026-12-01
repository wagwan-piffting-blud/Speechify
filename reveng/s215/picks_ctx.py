"""Held-out score of trained selectors split by whether the WORD CONTEXT occurs in the clean training clips (the same
split target_probe.py prints for the learned targets): seen context = text the clean clips already cover, new context
= text they do not. From voice_eval.sh's 9_picks.json of each model.
  source tom_env.sh; source donna_env.sh; S215_DENSE=... S215_FE=... S215_VD=... python picks_ctx.py TAG [TAG ...]"""
import json
import sys
from pathlib import Path

import numpy as np

from break_forms import parse
from gap_anatomy import keys_of
from tom_choice import DENSE, FE, SPLIT

M = Path("/home/wags/ctmp/s2lab/s215model")


def ctx_keys(stem):
    """{phone index: word-context key}"""
    words, _ = parse(FE / f"{stem}.fe")
    out = {}
    for (k1, _), (w, ph, tone, brk, p0) in zip(keys_of(words), words):
        for i in range(len(ph)):
            out[p0 + i] = k1
    return out


def main():
    rng = np.random.default_rng(1)
    stems = sorted(p.stem for p in DENSE.glob("*.json") if (FE / f"{p.stem}.fe").exists())
    stems = rng.permutation(stems).tolist()
    seen = set()
    for s in stems[:SPLIT[0]]:
        seen.update(ctx_keys(s).values())
    picks = {t: json.loads((M / t / "9_picks.json").read_text()) for t in sys.argv[1:]}
    first = picks[sys.argv[1]]
    keys = {s: ctx_keys(s) for s in first}
    tot = {True: 0, False: 0}
    ok = {t: {True: 0, False: 0} for t in picks}
    stock = {True: 0, False: 0}
    for stem, d in first.items():
        for s, u in d["gold"].items():
            if u < 0:
                continue
            new = keys[stem].get(int(s) // 2) not in seen
            tot[new] += 1
            stock[new] += d.get("stock", {}).get(s) == u
            for t, pk in picks.items():
                ok[t][new] += pk[stem]["model"].get(s) == u
    n = tot[True] + tot[False]
    print(f"{len(first)} held-out clips, {n} half-phones with 2.1.5's unit known: word context seen in the clean training clips {100 * tot[False] / n:.1f}%, new {100 * tot[True] / n:.1f}%")
    print(f"   {'model':12s} {'all':>7s} {'seen':>7s} {'new':>7s}")
    print(f"   {'stock 3.0.5':12s} {100 * (stock[True] + stock[False]) / n:6.1f}% {100 * stock[False] / max(tot[False], 1):6.1f}% {100 * stock[True] / max(tot[True], 1):6.1f}%")
    for t in picks:
        print(f"   {t:12s} {100 * (ok[t][True] + ok[t][False]) / n:6.1f}% {100 * ok[t][False] / max(tot[False], 1):6.1f}% {100 * ok[t][True] / max(tot[True], 1):6.1f}%")


if __name__ == "__main__":
    main()
