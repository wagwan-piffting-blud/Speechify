#!/usr/bin/env python3
"""Fetch the CANDIDATE issuance texts the matcher needs but does not have.

wb_text.py fetched exactly one product per capture: the one max(entered <=
capture) chose. That is the pairing under suspicion, so scoring it against its
alternatives requires the alternatives' TEXT -- and 661 of the 904 ambiguous
captures have none of it. Their listings show up to 6+ issuances; we hold one.

So the matcher has been picking among an arbitrary subset, which is why only
232 scored and why those 232 are not trustworthy either.

Bounded and polite: ~1692 distinct products, one request each, reusing the same
on-disk cache as every other IEM tool, so this is a one-time cost and re-runs
are free. Resumable -- anything already cached is skipped without a request.

    python wb_fetch_siblings.py --plan     # count only, zero requests
    python wb_fetch_siblings.py --go
"""
import argparse
import json
import sys
import time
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", action="store_true")
    ap.add_argument("--go", action="store_true")
    ap.add_argument("--delay", type=float, default=1.5)
    a = ap.parse_args()

    from wb_resolve import load_cache, candidates, wayback_dt
    from spfy4m.crs_recover import BASE, cached_get, db as iem_db

    listings, texts = load_cache()
    data = json.loads(VALSET.read_text(encoding="utf-8"))
    amb = [r for r in data["all"] if r["pairing"] == "ambiguous"]

    need = []
    seen = set()
    for r in amb:
        cands = candidates(listings, r["office"], r["pil"],
                           wayback_dt(r["timestamp"]))
        if len(cands) < 2:
            continue
        for _e, pid in cands:
            if pid and pid not in seen and texts.get(pid) is None:
                seen.add(pid)
                need.append(pid)

    print(f"{len(amb)} ambiguous captures")
    print(f"{len(need)} distinct product texts missing")
    print(f"~{len(need)*a.delay/60:.0f} minutes at {a.delay}s/request")
    if a.plan or not a.go:
        print("\n(plan only; pass --go to fetch)")
        return 0

    iem = iem_db()
    t0 = time.time()
    ok = fail = 0
    for i, pid in enumerate(need, 1):
        body, _cached = cached_get(iem, f"{BASE}/nwstext/{pid}", a.delay)
        if body:
            ok += 1
        else:
            fail += 1
        if i % 50 == 0 or i == len(need):
            el = time.time() - t0
            print(f"  [{i}/{len(need)}] ok={ok} fail={fail}  "
                  f"{el/60:.1f}m elapsed, ~{(len(need)-i)*el/i/60:.1f}m left")
    print(f"\n{ok} fetched, {fail} failed in {(time.time()-t0)/60:.1f} min")
    return 0


if __name__ == "__main__":
    sys.exit(main())
