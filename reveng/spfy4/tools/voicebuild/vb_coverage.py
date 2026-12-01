#!/usr/bin/env python3
"""What can Donna's corpus pronounce, and what will it fight?

DEMAND is the set of phone pairs the shipped 126k-entry lexicon actually asks
for. SUPPLY is the set Donna's broadcasts contain. A word is a "struggle word"
when pronouncing it needs a pair her corpus never produced, or produced so few
times that unit selection has no choice to make.

This is a supply-vs-demand count, not a comparison against a ceiling, so there
is no scale to mis-set: a pair is either in her corpus or it is not. The one
judgement call is the THIN threshold, and every threshold is reported rather
than one being picked.

⚠ Donna's side is measured from Whisper transcripts. That is admissible HERE
and nowhere near the pairing question: a misheard word perturbs a handful of
pair counts out of ~10^5, and the failure is local and dilutable. It would be
inadmissible as engine input.

    python vb_coverage.py                 # measure, write vb_coverage.json
    python vb_coverage.py --thin 20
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

from paths import WHISPER, DATA, REPO  # noqa: E402
import vb_fe  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

CMUDICT_C = REPO / "spfy" / "src" / "g2p" / "cmudict_data.c"
OUT = DATA / "vb_coverage.json"

_ENTRY = re.compile(r'^\s*\{"((?:[^"\\]|\\.)*)",\s*"([^"]*)"\}')
# Bare letters, abbreviations and possessive fragments are lexicon entries but
# not words anyone renders; they would inflate every count that follows.
_WORDLIKE = re.compile(r"^[a-z][a-z'-]*[a-z]$")


def lexicon():
    """Every renderable headword in the engine's shipped dictionary."""
    words = []
    with open(CMUDICT_C, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            m = _ENTRY.match(line)
            if not m:
                continue
            w = m.group(1)
            # CMUdict marks homographs as word(2); one spelling is enough.
            if "(" in w:
                continue
            if _WORDLIKE.match(w):
                words.append(w)
    return sorted(set(words))


def donna_texts():
    """Whisper text for every Donna recording, one entry per recording."""
    from wb_zone_cards import speakers
    spk = {p for p, s in speakers().items() if s == "donna"}
    texts = []
    for sc in WHISPER.rglob("*.json"):
        d = json.loads(sc.read_text(encoding="utf-8"))
        if str(d.get("audio", "")).lower() in spk:
            t = (d.get("text") or "").strip()
            if t:
                texts.append(t)
    return texts


def _sentences(text, cap=240):
    """Split to renderable lines. The FE takes a line at a time and long
    inputs cost nothing here, but a line must not carry an embedded newline."""
    parts = re.split(r"(?<=[.!?])\s+", re.sub(r"\s+", " ", text))
    out = []
    for p in parts:
        p = p.strip()
        while len(p) > cap:
            cut = p.rfind(" ", 0, cap)
            cut = cut if cut > 40 else cap
            out.append(p[:cut].strip())
            p = p[cut:].strip()
        if p:
            out.append(p)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--thin", type=int, default=20,
                    help="pair count at or below which supply is called thin")
    ap.add_argument("--vcf", default=str(REPO / "en-US" / "jill" / "jill.vcf"),
                    help="voice VCF naming the FE image; --vcf '' uses the "
                         "fast default FE, which disagrees with the renders "
                         "on 48.7%% of words")
    ap.add_argument("--workers", type=int,
                    default=min(24, os.cpu_count() or 4))
    ap.add_argument("--fast", action="store_true",
                    help="skip the synth cache and use a quicker FE. The "
                         "result is then NOT in the VIN's phone space and "
                         "must not be read against the shipped-voice ceiling")
    a = ap.parse_args()
    vcf = a.vcf or None

    print("reading the shipped lexicon ...")
    words = lexicon()
    print(f"  {len(words):,} renderable headwords")

    lex_fe = DATA / "vb_lex_fe.jsonl"
    use_synth = lex_fe.is_file() and not a.fast
    src = ("SYNTH (exact)" if use_synth
           else "the VOICE FE" if vcf else "the DEFAULT FE")
    print(f"phonemising Donna's corpus through {src} ...")
    texts = donna_texts()
    lines = [s for t in texts for s in _sentences(t)]
    print(f"  {len(texts)} recordings -> {len(lines):,} lines")
    if use_synth:
        vdir = REPO / "en-US" / "jill"
        seqs = [vb_fe.parse_block(b) for b in
                vb_fe.synth_bodies(lines, vdir, "jill", workers=a.workers)]
    else:
        seqs = vb_fe.phonemize(lines, workers=a.workers, vcf=vcf)

    supply_ph, supply_di = Counter(), Counter()
    for seq in seqs:
        for p in seq:
            if p is not vb_fe.BREAK:
                supply_ph[p] += 1
        supply_di.update(vb_fe.diphones(seq))
    print(f"  {sum(supply_ph.values()):,} phones, "
          f"{sum(supply_di.values()):,} adjacent pairs, "
          f"{len(supply_di):,} DISTINCT pairs")

    if use_synth:
        print(f"reading the SYNTH lexicon cache {lex_fe.name} ...")
        cache = {}
        for line in lex_fe.read_text(encoding="utf-8").splitlines():
            try:
                d = json.loads(line)
            except ValueError:
                continue
            cache[d["w"]] = d["p"]
        missing = [w for w in words if w not in cache]
        if missing:
            print(f"  ⚠ {len(missing):,} headwords are NOT in the cache; "
                  f"they are dropped rather than filled from another FE")
        words = [w for w in words if w in cache]
        wseqs = [cache[w] for w in words]
    else:
        print("phonemising the lexicon (this is the demand side) ...")
        wseqs = vb_fe.phonemize(words, workers=a.workers, vcf=vcf)
    demand_ph, demand_di = Counter(), Counter()
    word_di = {}
    for w, seq in zip(words, wseqs):
        d = vb_fe.diphones(seq)
        word_di[w] = d
        for p in seq:
            if p is not vb_fe.BREAK:
                demand_ph[p] += 1
        demand_di.update(d)
    print(f"  {len(demand_di):,} DISTINCT pairs demanded by the lexicon")

    missing = {p for p in demand_di if p not in supply_di}
    thin = {p for p in demand_di
            if 0 < supply_di.get(p, 0) <= a.thin}
    print("\nDIPHONE SUPPLY vs DEMAND")
    print(f"  demanded          {len(demand_di):,}")
    print(f"  Donna covers      {len(demand_di) - len(missing):,}  "
          f"({100.0 * (len(demand_di) - len(missing)) / len(demand_di):.1f}%)")
    print(f"  ABSENT            {len(missing):,}")
    print(f"  thin (<={a.thin})       {len(thin):,}")

    # THE CEILING. A percentage against demand is unreadable until a voice
    # that demonstrably works has been put through the identical count: if
    # Jill also leaves hundreds of pairs uncovered, then so may Donna.
    ceilings = {}
    ship = DATA / "vb_vin_diphones.json"
    if ship.is_file():
        print(f"\n  CEILING -- the same demand, measured on SHIPPED voices:")
        for v, rec in json.loads(ship.read_text(encoding="utf-8")).items():
            have = {tuple(k.split("-", 1)) for k in rec["pair_counts"]}
            cov = sum(1 for p in demand_di if p in have)
            thin_v = sum(1 for p in demand_di
                         if 0 < rec["pair_counts"].get(f"{p[0]}-{p[1]}", 0)
                         <= a.thin)
            ceilings[v] = {"covers": cov, "thin": thin_v,
                           "pct": 100.0 * cov / len(demand_di)}
            print(f"    {v:6s} covers {cov:,}/{len(demand_di):,}"
                  f"  ({100.0*cov/len(demand_di):5.1f}%)   thin {thin_v:,}")
        print("    Donna reads against THESE, not against 100%.")
    else:
        print(f"\n  ⚠ NO CEILING MEASURED. Run vb_vin_diphones.py first; "
              f"the percentage above has no scale until you do.")

    print("\nPHONE SUPPLY (engine inventory, not ARPAbet)")
    absent_ph = sorted(p for p in demand_ph if p not in supply_ph)
    print(f"  demanded {len(demand_ph)}   present {len(set(demand_ph) & set(supply_ph))}"
          f"   ABSENT {len(absent_ph)}  {absent_ph if absent_ph else ''}")
    print("  thinnest 10:")
    for p in sorted(demand_ph, key=lambda x: supply_ph.get(x, 0))[:10]:
        print(f"    {p:4s} supply {supply_ph.get(p,0):8,}   demand rank "
              f"{sorted(demand_ph, key=lambda x:-demand_ph[x]).index(p)+1:3d}")

    # A word is graded by its WORST pair: one absent pair is a hard join, and
    # counting how many it has matters less than that it has any.
    hard, soft = [], []
    for w, d in word_di.items():
        if not d:
            continue
        n_abs = sum(1 for pr in d if pr in missing)
        n_thin = sum(1 for pr in d if pr in thin)
        if n_abs:
            hard.append((w, n_abs, n_thin))
        elif n_thin:
            soft.append((w, 0, n_thin))
    print(f"\nSTRUGGLE WORDS out of {len(words):,} headwords")
    print(f"  contain an ABSENT pair   {len(hard):,}  "
          f"({100.0*len(hard)/len(words):.1f}%)")
    print(f"  only thin pairs          {len(soft):,}  "
          f"({100.0*len(soft)/len(words):.1f}%)")

    hard.sort(key=lambda t: -t[1])
    print("  worst 12 by absent-pair count:")
    for w, na, nt in hard[:12]:
        print(f"    {w:22s} {na} absent, {nt} thin")

    OUT.write_text(json.dumps({
        "thin_threshold": a.thin,
        "n_headwords": len(words),
        "donna": {
            "recordings": len(texts), "lines": len(lines),
            "phones": sum(supply_ph.values()),
            "pairs": sum(supply_di.values()),
            "distinct_pairs": len(supply_di),
            "phone_counts": dict(supply_ph),
        },
        "demand": {
            "distinct_pairs": len(demand_di),
            "phone_counts": dict(demand_ph),
        },
        "ceiling": ceilings,
        "absent_pairs": sorted(f"{a_}-{b_}" for a_, b_ in missing),
        "thin_pairs": sorted(f"{a_}-{b_}" for a_, b_ in thin),
        "struggle_hard": [w for w, _, _ in hard],
        "struggle_thin_only": [w for w, _, _ in soft],
    }, indent=1), encoding="utf-8")
    print(f"\nwrote {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
