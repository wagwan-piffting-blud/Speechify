#!/usr/bin/env python3
"""Resolve the ambiguous pairings: which cached issuance does each recording speak?

For every capture whose pairing is `ambiguous`, score its Whisper transcript
against EVERY cached issuance of its pil in the window, and pick the best if it
clears both gates.

⚠ THE THRESHOLD IS PROVISIONAL. The hard control -- same pil, different
issuance, which is the actual task -- had only 6 qualifying pairs, and that is
structural rather than fixable: `forced` means few issuances existed, so the
pairs whose answer is known are exactly the ones with the fewest siblings.
5/5 correctly-labelled pairs separated with margin median +0.333, but five
points does not license a precise cut.

So this reports the MARGIN DISTRIBUTION as an independent diagnostic that needs
no ground truth. A working discriminator should be BIMODAL: a cluster of
confident picks and a cluster of near-ties where several issuances genuinely
share their numbers. A flat distribution centred near zero would mean the
method is reading noise, whichever threshold is chosen.

Nothing is written to the database. Output is a JSON proposal for review.
"""
import argparse
import json
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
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
VALSET = SCRATCH / r"wb_valset.json"
OUT = SCRATCH / r"wb_resolved.json"

MIN_DISTINCT = 4


def wayback_dt(ts):
    return datetime(int(ts[0:4]), int(ts[4:6]), int(ts[6:8]),
                    int(ts[8:10]), int(ts[10:12]), int(ts[12:14]),
                    tzinfo=timezone.utc)


def load_cache():
    c = sqlite3.connect(f"file:{IEM_CACHE}?mode=ro", uri=True, timeout=60)
    listings, texts = {}, {}
    for url, body in c.execute("SELECT url, body FROM cache"):
        if "afos/list.json" in url:
            m = re.search(r"cccc=K?([A-Z]{3,4}).*date=(\d{4}-\d{2}-\d{2})", url)
            if m:
                try:
                    d = json.loads(body)
                except ValueError:
                    continue
                rowset = d.get("data", d) if isinstance(d, dict) else d
                listings[(m.group(1).lstrip("K").lower(), m.group(2))] = [
                    r for r in rowset if isinstance(r, dict)]
        elif "/nwstext/" in url:
            texts[url.rsplit("/", 1)[-1]] = body
    return listings, texts


def candidates(listings, office, pil, cap_dt):
    """Every cached issuance of `pil` entered at or before the capture."""
    out = []
    for delta in (0, 1):
        d = (cap_dt - timedelta(days=delta)).strftime("%Y-%m-%d")
        for r in listings.get((office, d), []):
            if r.get("pil") != pil:
                continue
            try:
                ent = datetime.fromisoformat(
                    r["entered"].replace("Z", "+00:00"))
            except (KeyError, ValueError, AttributeError):
                continue
            if ent <= cap_dt:
                out.append((ent, r.get("product_id")))
    seen, uniq = set(), []
    for ent, pid in sorted(out, reverse=True):
        if pid and pid not in seen:
            seen.add(pid)
            uniq.append((ent, pid))
    return uniq


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--threshold", type=float, default=0.15)
    a = ap.parse_args()

    from wb_match import (numbers, product_numbers, adjusted, set_pool,
                          sidecar_for)
    from spfy4m.vip_dict import broadcast_body
    from spfy4m import vip_dict as vd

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
    listings, texts = load_cache()
    print(f"  {len(listings)} office-days, {len(texts)} product texts")

    def nums_of(pid):
        raw = texts.get(pid)
        if raw is None:
            return None
        body, _ = vd.apply(broadcast_body(raw))
        return numbers(body)

    amb = [r for r in data["all"] if r["pairing"] == "ambiguous"]
    if a.limit:
        amb = amb[:a.limit]
    print(f"{len(amb)} ambiguous captures\n")

    results = []
    stat = Counter()
    for r in amb:
        sc = sidecar_for(r["audio"])
        if not sc.is_file():
            stat["no_transcript"] += 1
            continue
        tn = numbers(json.loads(sc.read_text(encoding="utf-8"))["text"])
        if len(set(tn)) < MIN_DISTINCT:
            stat["undecidable_few_numbers"] += 1
            continue
        cands = candidates(listings, r["office"], r["pil"],
                           wayback_dt(r["timestamp"]))
        cands = [(e, p) for e, p in cands if texts.get(p) is not None]
        if len(cands) < 2:
            stat["fewer_than_2_candidates"] += 1
            continue
        scored = []
        for ent, pid in cands:
            pn = nums_of(pid)
            if not pn:
                continue
            scored.append((adjusted(tn, pn), pid, ent.isoformat()))
        if len(scored) < 2:
            stat["fewer_than_2_scorable"] += 1
            continue
        scored.sort(reverse=True)
        margin = scored[0][0] - scored[1][0]
        stat["scored"] += 1
        results.append({
            "digest": r["digest"], "office": r["office"], "stem": r["stem"],
            "pil": r["pil"], "timestamp": r["timestamp"],
            "was": r["product_id"], "pick": scored[0][1],
            "score": round(scored[0][0], 4),
            "runner_up": round(scored[1][0], 4),
            "margin": round(margin, 4),
            "n_cand": len(scored), "n_distinct": len(set(tn)),
            "changed": scored[0][1] != r["product_id"],
        })

    print("outcome")
    for k, v in stat.most_common():
        print(f"  {k:28s} {v}")

    if not results:
        print("\nnothing scorable")
        return 0

    ms = sorted(x["margin"] for x in results)
    print(f"\nMARGIN DISTRIBUTION over {len(ms)} scored captures")
    buckets = [0.0, 0.02, 0.05, 0.10, 0.15, 0.20, 0.30, 0.50, 1.01]
    for lo, hi in zip(buckets, buckets[1:]):
        n = sum(1 for m in ms if lo <= m < hi)
        bar = "#" * int(60 * n / max(len(ms), 1))
        print(f"  {lo:4.2f}-{hi:4.2f}  {n:4d}  {bar}")
    print(f"  median {ms[len(ms)//2]:.3f}   "
          f"p90 {ms[int(.9*len(ms))]:.3f}   max {ms[-1]:.3f}")
    print("  BIMODAL = a confident cluster plus genuine near-ties (good).")
    print("  FLAT NEAR ZERO = the method is reading noise (bad), and no")
    print("  threshold rescues that.")

    acc = [x for x in results if x["margin"] >= a.threshold]
    chg = [x for x in acc if x["changed"]]
    print(f"\nAT THRESHOLD {a.threshold}")
    print(f"  resolved            {len(acc)} of {len(results)} scored")
    print(f"  agrees with lag rule{len(acc)-len(chg):5d}")
    print(f"  CHANGES the pairing {len(chg):5d}")
    print(f"  deferred            {len(results)-len(acc)}")

    OUT.write_text(json.dumps(results, indent=1), encoding="utf-8")
    print(f"\nwrote {OUT} (proposal only; nothing written to the DB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
