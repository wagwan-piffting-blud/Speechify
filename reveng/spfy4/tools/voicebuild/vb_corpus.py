#!/usr/bin/env python3
"""Assemble the Jill render corpus: what we already have, plus what is missing.

Two sources, kept separable because they answer different questions.

  EXISTING  the 967 recovered NWS products, envelope-stripped to the broadcast
            body. Real running text, real coarticulation, real phrase shapes,
            and -- the reason it is the right base -- exactly the domain the
            finished voice has to speak. Every line is verbatim product text,
            so the transcript is perfect by construction and no ASR is in the
            loop anywhere.

  COVERAGE  one carrier sentence per word that Donna's own corpus cannot build
            cleanly, as measured by vb_coverage.py. `hard` words need a phone
            pair her broadcasts never produced at all; `thin` words need one
            she produced so few times the selector has no choice to make.

⚠ These renders are JILL, and Jill audio can never enter a Donna voice. They
exist to test the BUILD, not to fill Donna's gaps -- if the pipeline cannot
round-trip a voice we generated ourselves, on material we chose to be hard, it
cannot build Donna either. The gaps themselves are unfixable from Donna's
audio: she never said those pairs, and no amount of tooling invents them.

    python vb_corpus.py                 # write the manifest
    python vb_corpus.py --tier hard     # skip the 47k thin-only words
"""
import argparse
import json
import os
import re
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, os.path.dirname(HERE))

from paths import DATA, WAYBACK_TEXT  # noqa: E402
import vb_fe  # noqa: E402
import vip_format as vf  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

COVERAGE = DATA / "vb_coverage.json"
OUT = DATA / "vb_corpus.json"

CARRIER = "Say {} again."

# `.TONIGHT...Mostly clear.` is a heading glued to its first sentence. Left
# alone the FE reads the dots as an ellipsis and the heading loses its stress.
_HEADING = re.compile(r"^\.([A-Z][A-Z0-9 /'-]{1,40})\.\.\.\s*")
_ALPHA = re.compile(r"[A-Za-z]")
_BAD = re.compile(r"[|<>{}\[\]\\^~=*#@]|\$\$|https?:")


def _clean_lines(body):
    """Broadcast body -> candidate sentences, tables and codes discarded."""
    body = _HEADING.sub(lambda m: m.group(1).capitalize() + ". ", body)
    body = re.sub(r"\s*\n\s*", " ", body)
    out = []
    for s in re.split(r"(?<=[.!?])\s+", body):
        s = s.strip()
        if not s or _BAD.search(s):
            continue
        words = s.split()
        if not (3 <= len(words) <= 30):
            continue
        # A forecast table is mostly digits; a spoken sentence is mostly not.
        letters = len(_ALPHA.findall(s))
        if letters < 0.55 * len(s.replace(" ", "")):
            continue
        out.append(s)
    return out


def existing_corpus():
    """Every distinct spoken sentence in the recovered product texts."""
    seen, rows = set(), []
    files = sorted(WAYBACK_TEXT.rglob("*.txt"))
    for p in files:
        office = p.parent.name
        nnn = p.stem.split("_")[-1][3:6] if "_" in p.stem else None
        raw = p.read_text(encoding="utf-8", errors="replace")
        try:
            body, _ = vf.strip_envelope(raw, office=office, nnn=nnn)
        except Exception:                       # noqa: BLE001
            body = raw
        for s in _clean_lines(body):
            k = re.sub(r"[^a-z0-9 ]", "", s.lower())
            k = re.sub(r"\s+", " ", k).strip()
            if k and k not in seen:
                seen.add(k)
                rows.append({"text": s, "source": "existing", "office": office})
    return rows, len(files)


def coverage_corpus(tier):
    """One carrier sentence per word Donna's corpus cannot build cleanly."""
    if not COVERAGE.is_file():
        raise SystemExit(f"missing {COVERAGE}; run vb_coverage.py first")
    cov = json.loads(COVERAGE.read_text(encoding="utf-8"))
    rows = []
    for name in ("struggle_hard", "struggle_thin_only"):
        if tier == "hard" and name != "struggle_hard":
            continue
        kind = "hard" if name == "struggle_hard" else "thin"
        for w in cov[name]:
            rows.append({"text": CARRIER.format(w), "source": "coverage",
                         "word": w, "tier": kind})
    return rows, cov


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tier", choices=("hard", "all"), default="all")
    a = ap.parse_args()

    print("stripping the recovered products ...")
    ex, n_files = existing_corpus()
    print(f"  {n_files} products -> {len(ex):,} distinct sentences")

    print("loading the struggle list ...")
    cv, cov = coverage_corpus(a.tier)
    n_hard = sum(1 for r in cv if r.get("tier") == "hard")
    print(f"  {n_hard:,} hard + {len(cv)-n_hard:,} thin = {len(cv):,} carriers")

    # ⚠ IDS MUST SURVIVE A RE-RUN. They were positional, so re-running after
    # the struggle list changed would have re-pointed every id at a different
    # sentence while 78,148 renders on disk still carried the old ones --
    # silently relabelling the whole corpus. Existing texts keep the id they
    # were rendered under; only genuinely new text gets a fresh one.
    rows = ex + cv
    known, used = {}, set()
    if OUT.is_file():
        for old in json.loads(OUT.read_text(encoding="utf-8"))["rows"]:
            known[old["text"]] = old["id"]
            used.add(old["id"])
    n_new = 0
    counter = 0
    for r in rows:
        rid = known.get(r["text"])
        if rid is None:
            pfx = r["source"][:3]
            while f"{pfx}{counter:06d}" in used:
                counter += 1
            rid = f"{pfx}{counter:06d}"
            used.add(rid)
            n_new += 1
        r["id"] = rid
    live = {r["text"] for r in rows}
    orphan = [t for t in known if t not in live]
    if known:
        print(f"  ids: {len(rows)-n_new:,} reused, {n_new:,} new, "
              f"{len(orphan):,} previously rendered and no longer required")

    # ⚠ BOTH ARMS IN THE SYNTH'S PHONE SPACE. Donna's gaps are measured there,
    # so measuring the corpus with the default FE compares two different
    # inventories and invents a shortfall -- it read 84.8% that way, against a
    # demand set the corpus is built from and therefore covers by
    # construction. Carrier words come from the lexicon cache (exact synth
    # phones, no render needed); prose comes from its own .fe sidecar.
    print("\ncounting corpus pairs from the SYNTH phone stream ...")
    lex = {}
    lex_fe = DATA / "vb_lex_fe.jsonl"
    if lex_fe.is_file():
        for line in lex_fe.read_text(encoding="utf-8").splitlines():
            try:
                d = json.loads(line)
            except ValueError:
                continue
            lex[d["w"]] = d["p"]
    render_dir = (DATA.parent.parent / "en-US" / "jillrt" / "output"
                  / "render")
    pairs, pending = Counter(), 0
    for r in rows:
        if r["source"] == "coverage":
            seq = lex.get(r["word"])
            if seq is None:
                pending += 1
                continue
            pairs.update(zip(seq, seq[1:]))
        else:
            fe = render_dir / f"{r['id']}.fe"
            if not fe.is_file():
                pending += 1
                continue
            seq = vb_fe.parse_block(fe.read_text(encoding="utf-8",
                                                 errors="replace"))
            pairs.update(vb_fe.diphones(seq))
    words = sum(len(r["text"].split()) for r in rows)
    print(f"  {len(rows):,} lines, {words:,} words, "
          f"{len(pairs):,} DISTINCT pairs"
          + (f", {pending:,} not yet measurable" if pending else ""))

    demand = set()
    ship = DATA / "vb_vin_diphones.json"
    dem_n = cov["demand"]["distinct_pairs"]
    absent = {tuple(k.split("-", 1)) for k in cov["absent_pairs"]}
    thin = {tuple(k.split("-", 1)) for k in cov["thin_pairs"]}
    demand = absent | thin
    hit = sum(1 for p in demand if p in pairs)
    print(f"\n  of Donna's {len(demand):,} absent+thin pairs, this corpus "
          f"exercises {hit:,} ({100.0*hit/max(len(demand),1):.1f}%)")
    miss = sorted(f"{x}-{y}" for x, y in demand if (x, y) not in pairs)
    if miss:
        # A single-word carrier can only exercise WITHIN-word pairs, so a
        # genuine miss here means a gap that lives at a word JUNCTION.
        # ⚠ Check the phone spaces first: a mismatched FE between the two
        # arms produced a 135-pair "miss" list once, and every one of them
        # was an artefact rather than a real junction gap.
        print(f"  never exercised ({len(miss)}) -- verify both arms use the "
              f"synth phone space BEFORE reading this as a junction gap:")
        print(f"    {', '.join(miss[:20])}"
              f"{' ...' if len(miss) > 20 else ''}")
        print("    a one-word carrier cannot reach these; they need running "
              "text chosen for the junction.")
    if ship.is_file():
        j = json.loads(ship.read_text(encoding="utf-8")).get("jill", {})
        jp = {tuple(k.split("-", 1)) for k in j.get("pair_counts", {})}
        print(f"  corpus pairs also in Jill's shipped inventory: "
              f"{sum(1 for p in pairs if p in jp):,}/{len(pairs):,}")
    print(f"  (lexicon demand for reference: {dem_n:,} pairs)")

    OUT.write_text(json.dumps({
        "tier": a.tier,
        "n_existing": len(ex), "n_coverage": len(cv),
        "carrier": CARRIER,
        "rows": rows,
    }, indent=1), encoding="utf-8")
    print(f"\nwrote {OUT}  ({len(rows):,} lines to render)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
