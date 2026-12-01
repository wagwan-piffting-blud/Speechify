#!/usr/bin/env python3
"""The HARD control: can the matcher tell two ISSUANCES OF THE SAME PIL apart?

wb_match.py --controls used decoys that were DIFFERENT PRODUCTS from the same
office. That is the easy version of the problem and it is not the problem we
have. The 904 ambiguous pairings are ambiguous precisely because several
issuances of the SAME pil sat in the window -- same office, same product type,
same boilerplate, largely the same numbers, differing only in the values that
changed between issuances.

Reporting the easy separation as if it licensed the hard task would be the
same error as reading a comparison against a ceiling that never applied to it.
So this rebuilds the control with sibling issuances as decoys, drawn from the
IEM cache (zero requests), and measures separation on the actual task.

PRE-REGISTERED, written before the run:
  * If sibling separation holds up (true beats every sibling in most cases,
    with a margin comparable to the easy control), the method is usable and a
    threshold can be set from it.
  * If it collapses, the method distinguishes PRODUCTS but not ISSUANCES, and
    it cannot resolve the ambiguous set -- which would be a real finding and
    would leave the 904 exactly where they are.
  * Anything in between: report the decidable fraction honestly and set the
    threshold where the observed false-positive rate is acceptable, stated.
"""
import json
import re
import sqlite3
import sys
from collections import defaultdict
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

DATA = DATA
IEM_CACHE = DATA / "iem_cache.sqlite"
DB = DATA / "wayback.sqlite"
VALSET = SCRATCH / r"wb_valset.json"


def cache_map():
    """url -> body, for every cached IEM response. Zero network."""
    c = sqlite3.connect(f"file:{IEM_CACHE}?mode=ro", uri=True, timeout=60)
    return dict(c.execute("SELECT url, body FROM cache"))


def sibling_texts(cache, pil, exclude_id):
    """Every OTHER cached issuance of `pil`, as raw product text."""
    out = {}
    for url, body in cache.items():
        if "/nwstext/" not in url:
            continue
        pid = url.rsplit("/", 1)[-1]
        if not pid.endswith(pil) and f"-{pil}" not in pid:
            continue
        if pid == exclude_id:
            continue
        out[pid] = body
    return out


def main():
    from wb_match import (numbers, product_numbers, score, adjusted,
                          set_pool, sidecar_for)

    data = json.loads(VALSET.read_text(encoding="utf-8"))

    pool = []
    for r in data["all"][:120]:
        try:
            pn, _ = product_numbers(r["text_path"])
        except OSError:
            continue
        pool.extend(pn)
    set_pool(pool)

    print("loading IEM cache ...")
    cache = cache_map()
    ntext = sum(1 for u in cache if "/nwstext/" in u)
    print(f"  {len(cache)} cached responses, {ntext} product texts\n")

    from spfy4m.vip_dict import broadcast_body
    from spfy4m import vip_dict as vd

    def nums_from_raw(raw):
        body = broadcast_body(raw)
        body, _ = vd.apply(body)
        return numbers(body)

    rows = []
    for r in data["forced"]:
        sc = sidecar_for(r["audio"])
        if not sc.is_file():
            continue
        tr = json.loads(sc.read_text(encoding="utf-8"))
        tn = numbers(tr["text"])
        if len(set(tn)) < 4:
            continue                       # undecidable by construction
        sibs = sibling_texts(cache, r["pil"], r["product_id"])
        if not sibs:
            continue
        pn, _ = product_numbers(r["text_path"])
        s_true = adjusted(tn, pn)
        sib_scores = sorted(
            ((adjusted(tn, nums_from_raw(b)), pid) for pid, b in sibs.items()),
            reverse=True)
        rows.append({"stem": r["stem"], "pil": r["pil"], "n_tr": len(tn),
                     "n_dis": len(set(tn)), "true": s_true,
                     "n_sib": len(sibs),
                     "best_sib": sib_scores[0][0] if sib_scores else float("nan"),
                     "best_sib_id": sib_scores[0][1] if sib_scores else "",
                     "product_id": r["product_id"]})

    if not rows:
        print("no forced pair has cached sibling issuances -- the hard "
              "control cannot be run from cache alone.", file=sys.stderr)
        return 2

    print(f"{len(rows)} decidable forced pairs WITH sibling issuances cached\n")
    print(f"  {'stem':13s} {'pil':8s} {'#dis':>4s} {'sibs':>5s} "
          f"{'TRUE':>7s} {'best sib':>9s} {'margin':>7s}")
    wins = ties = losses = 0
    margins = []
    for r in rows:
        m = r["true"] - r["best_sib"]
        margins.append(m)
        if m > 0:
            wins += 1
        elif m == 0:
            ties += 1
        else:
            losses += 1
        print(f"  {r['stem']:13s} {r['pil']:8s} {r['n_dis']:4d} "
              f"{r['n_sib']:5d} {r['true']:7.3f} {r['best_sib']:9.3f} "
              f"{m:7.3f}")

    margins.sort()
    print(f"\nHARD SEPARATION (same pil, different issuance)")
    print(f"  true beats every sibling : {wins}/{len(rows)}"
          f"   ties {ties}   LOSSES {losses}")
    print(f"  margin  median {margins[len(margins)//2]:+.3f}   "
          f"min {margins[0]:+.3f}   max {margins[-1]:+.3f}")
    print(f"  compare EASY control (different products): median +0.500")

    for t in (0.05, 0.10, 0.15, 0.20, 0.30):
        acc = sum(1 for m in margins if m >= t)
        bad = sum(1 for m in margins if 0 < m < t)
        print(f"  threshold {t:.2f}: accepts {acc}/{len(margins)}"
              f"  (defers {len(margins)-acc})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
