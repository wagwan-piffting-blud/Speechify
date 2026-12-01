#!/usr/bin/env python3
"""Assemble the validation set for the Whisper number-matcher, BEFORE any GPU.

The matcher's job is to pick, among N candidate IEM issuances, the one a
recording actually speaks. That is only worth building if a KNOWN-CORRECT pair
scores measurably higher than a KNOWN-WRONG one, and that separation has to be
measured on material where the answer is not in doubt.

  POSITIVE control  pairing='forced' -- exactly one issuance was possible, so
                    the pairing is forced by construction, not by the lag
                    assumption. Also wb_pairs.json how='only'.
  NEGATIVE control  manufactured: the same audio against a DIFFERENT product
                    from the same office. If the score does not drop, the
                    metric is measuring "is this weather text" rather than
                    "is this THE text", and it is useless for disambiguation.

Writes SCRATCH/wb_valset.json. Read-only against the corpus.
"""
import json
import sqlite3
import sys
from collections import Counter
from pathlib import Path
from paths import (REPO, TOOLS, HERE, DATA, SCRATCH, CRS, BUILD,  # noqa: F401
                   SYNTH_EXE, ensure)

for _s in (sys.stdout, sys.stderr):      # cp1252 console kills the warn glyph
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

DB = DATA / r"wayback.sqlite"
AUDIO_ROOTS = [CRS / r"wayback"]
OUT = SCRATCH / r"wb_valset.json"


def find_audio(office, timestamp, stem):
    """Wayback audio is <root>/<office>/<timestamp>_<STEM>.mp3."""
    for root in AUDIO_ROOTS:
        d = root / (office or "")
        if not d.is_dir():
            continue
        for ext in (".mp3", ".wav", ".WAV"):
            p = d / f"{timestamp}_{stem}{ext}"
            if p.is_file():
                return p
        hits = list(d.glob(f"{timestamp}_*"))
        if hits:
            return hits[0]
    return None


def main():
    c = sqlite3.connect(f"file:{DB}?mode=ro", uri=True, timeout=60)
    rows = c.execute(
        "SELECT digest, office, stem, timestamp, pil, path, pairing, "
        "       n_candidates, product_id "
        "FROM texts WHERE status='ok' AND path IS NOT NULL "
        "ORDER BY pairing, office").fetchall()
    print(f"{len(rows)} resolved texts")
    print("  " + ", ".join(f"{k}:{v}" for k, v in
                           Counter(r[6] for r in rows).most_common()))

    have, missing = [], 0
    for digest, office, stem, ts, pil, path, pairing, ncand, pid in rows:
        ap = find_audio(office, ts, stem)
        if not ap:
            missing += 1
            continue
        if not Path(path).is_file():
            continue
        have.append({
            "digest": digest, "office": office, "stem": stem,
            "timestamp": ts, "pil": pil, "text_path": path,
            "audio": str(ap), "pairing": pairing,
            "n_candidates": ncand, "product_id": pid,
        })
    print(f"\n{len(have)} have BOTH audio and text on disk "
          f"({missing} audio not found)")
    print("  " + ", ".join(f"{k}:{v}" for k, v in
                           Counter(r["pairing"] for r in have).most_common()))

    forced = [r for r in have if r["pairing"] == "forced"]
    print(f"\nPOSITIVE control available: {len(forced)} forced pairs")
    for r in forced[:12]:
        print(f"  {r['office']:5s} {r['stem']:12s} {r['pil']:8s} "
              f"n_cand={r['n_candidates']}")

    # Negative controls: for each forced pair, another product from the SAME
    # office. Same office keeps register/vocabulary constant, so the only thing
    # that differs is WHICH product -- which is exactly the discrimination
    # being tested.
    by_office = {}
    for r in have:
        by_office.setdefault(r["office"], []).append(r)
    negs = 0
    for r in forced:
        pool = [q for q in by_office.get(r["office"], [])
                if q["product_id"] != r["product_id"]]
        r["decoys"] = [q["text_path"] for q in pool[:8]]
        negs += len(r["decoys"])
    print(f"\nNEGATIVE controls: {negs} decoy texts across {len(forced)} pairs")
    thin = [r["stem"] for r in forced if len(r["decoys"]) < 2]
    if thin:
        print(f"  ⚠ {len(thin)} forced pairs have <2 decoys "
              f"(same-office pool too small): {thin[:6]}")

    OUT.write_text(json.dumps(
        {"forced": forced, "all": have}, indent=1), encoding="utf-8")
    print(f"\nwrote {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
