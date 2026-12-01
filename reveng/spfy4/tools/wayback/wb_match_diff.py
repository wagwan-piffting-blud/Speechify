#!/usr/bin/env python3
"""Score ONLY the material that discriminates. Same controls, so it is comparable.

Siblings differ over a median of 9 words and agree over ~2000. Scoring whole
documents therefore compares mostly shared text, both candidates match the
transcript nearly equally, and the margin collapses -- which is exactly the
0.018 median we measured. The discriminating evidence was never missing; it was
diluted by material that cannot discriminate.

METHOD -- EXCLUSIVE EVIDENCE. For a candidate set C1..Ck, a token is exclusive
to Ci if it appears in Ci and in NO other candidate. Those tokens, and only
those, can decide the question. Score Ci by the IDF-weighted fraction of its
exclusive tokens that were actually heard.

Everything shared is discarded rather than averaged in. That is the whole idea.

⚠ This can fail in a way the previous attempts could not: a 9-word span is a
small target for ASR, so if Whisper garbles it there is no fallback -- the
shared text that used to prop the score up is gone by design. That is a real
risk, and the controls are what decide it.

Reported on the SAME three arms as before so the comparison is honest:
  EASY  forced pairs vs different-product decoys
  HARD  forced pairs vs sibling issuances of the same pil
  REAL  the 904 ambiguous captures -- margin distribution
"""
import json
import math
import re
import sys
from collections import Counter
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
TOK = re.compile(r"[a-z]+|\d+")
_IDF, _DEF = {}, 1.0


def toks(t):
    return TOK.findall(t.lower())


def build_idf(docs):
    global _DEF
    df, n = Counter(), 0
    for d in docs:
        n += 1
        for w in set(d):
            df[w] += 1
    if not n:
        return
    for w, c in df.items():
        _IDF[w] = math.log(n / c)
    _DEF = math.log(n)


def exclusive_scores(heard, cand_toks):
    """-> [(score, index)] using ONLY tokens exclusive to each candidate.

    A candidate with no exclusive tokens is indistinguishable from the union of
    the others and scores None; that is reported rather than silently zeroed.
    """
    sets = [set(t) for t in cand_toks]
    hs = set(heard)
    out = []
    for i, s in enumerate(sets):
        others = set()
        for j, o in enumerate(sets):
            if j != i:
                others |= o
        excl = s - others
        if not excl:
            out.append((None, i, 0))
            continue
        den = sum(_IDF.get(w, _DEF) for w in excl)
        num = sum(_IDF.get(w, _DEF) for w in excl if w in hs)
        out.append((num / den if den else 0.0, i, len(excl)))
    return out


def rank(heard, cand_toks):
    """-> (best_score, margin, best_index, n_with_evidence)"""
    sc = exclusive_scores(heard, cand_toks)
    have = [(s, i) for s, i, _n in sc if s is not None]
    if len(have) < 2:
        return None, None, None, len(have)
    have.sort(reverse=True)
    return have[0][0], have[0][0] - have[1][0], have[0][1], len(have)


def main():
    from wb_match import sidecar_for, product_numbers
    from wb_resolve import load_cache, candidates, wayback_dt
    from wb_match_hard import sibling_texts
    from spfy4m.vip_dict import broadcast_body
    from spfy4m import vip_dict as vd

    listings, texts = load_cache()
    data = json.loads(VALSET.read_text(encoding="utf-8"))
    cache = {}

    def body_toks(pid):
        if pid not in cache:
            raw = texts.get(pid)
            cache[pid] = None if raw is None else \
                toks(vd.apply(broadcast_body(raw))[0])
        return cache[pid]

    def path_toks(p):
        raw = Path(p).read_text(encoding="utf-8", errors="replace")
        return toks(vd.apply(broadcast_body(raw))[0])

    print("building IDF ...")
    build_idf(t for t in (body_toks(p) for p in texts) if t)
    print(f"  {len(_IDF)} vocabulary\n")

    def heard_of(r):
        sc = sidecar_for(r["audio"])
        if not sc.is_file():
            return None
        return toks(json.loads(sc.read_text(encoding="utf-8"))["text"])

    # ---------------- EASY ------------------------------------------------
    print("EASY control (different products as decoys)")
    w = t = l = 0
    ms = []
    for r in data["forced"]:
        h = heard_of(r)
        if not h or not r.get("decoys"):
            continue
        cands = [path_toks(r["text_path"])] + [path_toks(d)
                                               for d in r["decoys"]]
        best, marg, idx, _n = rank(h, cands)
        if marg is None:
            continue
        m = marg if idx == 0 else -(marg or 0)
        ms.append(m)
        w += idx == 0 and marg > 0
        t += marg == 0
        l += idx != 0
    ms.sort()
    print(f"  true wins {w}/{len(ms)}   ties {t}   LOSSES {l}")
    if ms:
        print(f"  margin median {ms[len(ms)//2]:+.3f}   min {ms[0]:+.3f}")
    print("  numbers same arm: 18/25, 6 ties, median +0.444")
    print("  words   same arm: 22/25, 1 tie,  median +0.301")

    # ---------------- HARD ------------------------------------------------
    print("\nHARD control (sibling issuances of the same pil)")
    w = t = l = 0
    ms = []
    for r in data["forced"]:
        h = heard_of(r)
        if not h:
            continue
        sibs = sibling_texts(texts, r["pil"], r["product_id"])
        if not sibs:
            continue
        cands = [path_toks(r["text_path"])] + [
            toks(vd.apply(broadcast_body(b))[0]) for b in sibs.values()]
        best, marg, idx, _n = rank(h, cands)
        if marg is None:
            continue
        m = marg if idx == 0 else -(marg or 0)
        ms.append(m)
        w += idx == 0 and marg > 0
        t += marg == 0
        l += idx != 0
    ms.sort()
    print(f"  true wins {w}/{len(ms)}   ties {t}   LOSSES {l}")
    if ms:
        print(f"  margin median {ms[len(ms)//2]:+.3f}   min {ms[0]:+.3f}")
    print("  numbers same arm: 5/6, median +0.333")

    # ---------------- REAL ------------------------------------------------
    print("\nREAL set (904 ambiguous, full candidate sets)")
    amb = [r for r in data["all"] if r["pairing"] == "ambiguous"]
    ms, changed, noev = [], 0, 0
    for r in amb:
        h = heard_of(r)
        if not h:
            continue
        cands = candidates(listings, r["office"], r["pil"],
                           wayback_dt(r["timestamp"]))
        pids = [p for _e, p in cands if body_toks(p)]
        if len(pids) < 2:
            continue
        best, marg, idx, nev = rank(h, [body_toks(p) for p in pids])
        if marg is None:
            noev += 1
            continue
        ms.append(marg)
        if pids[idx] != r["product_id"]:
            changed += 1
    ms.sort()
    print(f"  {len(ms)} scored   ({noev} had <2 candidates with any "
          f"exclusive evidence)")
    buckets = [0.0, 0.02, 0.05, 0.10, 0.15, 0.20, 0.30, 0.50, 1.01]
    for lo, hi in zip(buckets, buckets[1:]):
        n = sum(1 for m in ms if lo <= m < hi)
        bar = "#" * int(56 * n / max(len(ms), 1))
        print(f"    {lo:4.2f}-{hi:4.2f}  {n:4d}  {bar}")
    if ms:
        print(f"  median {ms[len(ms)//2]:.3f}   "
              f"p90 {ms[int(.9*len(ms))]:.3f}   max {ms[-1]:.3f}")
    print("  numbers same set: median 0.018, p90 0.125")
    print("  words   same set: median 0.014, p90 0.111")
    for th in (0.05, 0.10, 0.15, 0.20):
        print(f"  threshold {th:.2f}: resolves {sum(1 for m in ms if m >= th)}"
              f" of {len(ms)}")
    print(f"  would CHANGE the lag-rule pick in {changed} cases")
    return 0


if __name__ == "__main__":
    sys.exit(main())
