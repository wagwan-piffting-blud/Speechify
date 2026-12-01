#!/usr/bin/env python3
"""Does WORD evidence separate sibling issuances where numbers did not?

The numbers failed for a diagnosable reason, not a mysterious one: successive
issuances of a routine product reuse their values. In the AKQ example both
candidates say "HIGHS AROUND 60"; what differs is "THEN PARTLY SUNNY" against
"A SLIGHT CHANCE OF RAIN SHOWERS THIS MORNING". The discriminating information
is lexical.

Whisper is less reliable on words than on digits -- which is exactly why the
numbers-first approach was the right thing to try first -- but it does not need
to be perfect. It needs to carry more signal than the digits did, and that is
measurable on the same controls.

SCORE: IDF-WEIGHTED BAG CONTAINMENT. Every word heard is weighted by how rare
it is across the candidate pool, then the score is the fraction of that weight
present in a candidate. Boilerplate ("the", "weather", "forecast") appears in
every sibling and gets almost no weight; a place name or a specific phrase
appears in one and carries most of it. O(n+m), so it runs over the whole set.

Measured on the SAME controls as the number matcher, so the two are comparable:
  easy   forced pairs vs different-product decoys
  hard   forced pairs vs sibling issuances of the same pil
  real   the 825 scored ambiguous captures -- margin distribution
"""
import json
import math
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from paths import (REPO, TOOLS, HERE, DATA, SCRATCH, CRS, BUILD,  # noqa: F401
                   SYNTH_EXE, ensure)

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

sys.path.insert(0, str(HERE))
TOOLS = TOOLS
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(TOOLS / "spfy4m"))

VALSET = SCRATCH / r"wb_valset.json"
WORD = re.compile(r"[a-z]+")
_IDF = {}
_DEFAULT_IDF = 1.0


def toks(t):
    return WORD.findall(t.lower())


def build_idf(docs):
    """docs = iterable of token lists."""
    global _DEFAULT_IDF
    df = Counter()
    n = 0
    for d in docs:
        n += 1
        for w in set(d):
            df[w] += 1
    if not n:
        return
    for w, c in df.items():
        _IDF[w] = math.log(n / c)
    _DEFAULT_IDF = math.log(n)          # unseen word = maximally rare


def wscore(heard, cand):
    """IDF-weighted fraction of the heard words present in the candidate."""
    if not heard:
        return 0.0
    have = set(cand)
    num = den = 0.0
    for w in set(heard):
        wt = _IDF.get(w, _DEFAULT_IDF)
        den += wt
        if w in have:
            num += wt
    return num / den if den else 0.0


def main():
    from wb_match import product_numbers, sidecar_for
    from wb_resolve import load_cache, candidates, wayback_dt
    from spfy4m.vip_dict import broadcast_body
    from spfy4m import vip_dict as vd

    listings, texts = load_cache()
    data = json.loads(VALSET.read_text(encoding="utf-8"))

    cache = {}

    def body_toks(pid):
        if pid not in cache:
            raw = texts.get(pid)
            if raw is None:
                cache[pid] = None
            else:
                b, _ = vd.apply(broadcast_body(raw))
                cache[pid] = toks(b)
        return cache[pid]

    print("building IDF over all cached products ...")
    build_idf(t for t in (body_toks(p) for p in texts) if t)
    print(f"  {len(_IDF)} vocabulary, default idf {_DEFAULT_IDF:.2f}\n")

    def path_toks(p):
        raw = Path(p).read_text(encoding="utf-8", errors="replace")
        b, _ = vd.apply(broadcast_body(raw))
        return toks(b)

    # ---- EASY control: forced pairs vs different-product decoys ----------
    print("EASY control (different products as decoys)")
    wins = ties = losses = 0
    margins = []
    for r in data["forced"]:
        sc = sidecar_for(r["audio"])
        if not sc.is_file() or not r.get("decoys"):
            continue
        heard = toks(json.loads(sc.read_text(encoding="utf-8"))["text"])
        st = wscore(heard, path_toks(r["text_path"]))
        sd = max(wscore(heard, path_toks(d)) for d in r["decoys"])
        m = st - sd
        margins.append(m)
        wins += m > 0
        ties += m == 0
        losses += m < 0
    margins.sort()
    print(f"  true beats every decoy : {wins}/{len(margins)}   "
          f"ties {ties}   LOSSES {losses}")
    print(f"  margin median {margins[len(margins)//2]:+.3f}   "
          f"min {margins[0]:+.3f}")
    print("  numbers, same control  : 18/25, 6 ties, median +0.444")

    # ---- REAL: the ambiguous captures, full candidate sets ---------------
    print("\nREAL set (sibling issuances, full candidate sets)")
    amb = [r for r in data["all"] if r["pairing"] == "ambiguous"]
    ms, changed, scored = [], 0, 0
    for r in amb:
        sc = sidecar_for(r["audio"])
        if not sc.is_file():
            continue
        heard = toks(json.loads(sc.read_text(encoding="utf-8"))["text"])
        if len(set(heard)) < 12:
            continue
        cands = candidates(listings, r["office"], r["pil"],
                           wayback_dt(r["timestamp"]))
        ss = []
        for _e, pid in cands:
            bt = body_toks(pid)
            if bt:
                ss.append((wscore(heard, bt), pid))
        if len(ss) < 2:
            continue
        ss.sort(reverse=True)
        scored += 1
        ms.append(ss[0][0] - ss[1][0])
        if ss[0][1] != r["product_id"]:
            changed += 1

    ms.sort()
    print(f"  {scored} scored")
    buckets = [0.0, 0.02, 0.05, 0.10, 0.15, 0.20, 0.30, 0.50, 1.01]
    for lo, hi in zip(buckets, buckets[1:]):
        n = sum(1 for m in ms if lo <= m < hi)
        bar = "#" * int(56 * n / max(len(ms), 1))
        print(f"    {lo:4.2f}-{hi:4.2f}  {n:4d}  {bar}")
    print(f"  median {ms[len(ms)//2]:.3f}   p90 {ms[int(.9*len(ms))]:.3f}   "
          f"max {ms[-1]:.3f}")
    print(f"  numbers, same set      : median 0.018, p90 0.125")
    for t in (0.05, 0.10, 0.15):
        print(f"  threshold {t:.2f}: resolves {sum(1 for m in ms if m >= t)}"
              f" of {len(ms)}")
    print(f"  would CHANGE the lag-rule pick in {changed} cases")
    return 0


if __name__ == "__main__":
    sys.exit(main())
