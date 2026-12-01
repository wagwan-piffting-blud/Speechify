#!/usr/bin/env python3
"""The CEILING for any coverage claim: what a SHIPPED inventory actually holds.

"Donna covers N% of the lexicon's phone pairs" means nothing on its own. The
question is what a voice that demonstrably works covers, and nobody has ever
measured that here. Jill and Tom ship; whatever they cover is, by construction,
enough to be a usable voice, so their figure is the scale every Donna number
has to be read against.

Adjacency is taken as lp-adjacency inside one VDB recording. That is the
engine's own definition of a free join -- consecutive `local_pos_ms` in the
same `file_idx` is exactly the case the selector pays no join cost for -- and
it is the only definition the VIN can answer. It deliberately does NOT claim
the two halves were neighbours in the original studio session; the VDB is a
splice, and that question is not decidable from the index.

    python vb_vin_diphones.py                    # jill and tom
    python vb_vin_diphones.py --voice jill
"""
import argparse
import json
import os
import subprocess
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))

from paths import BUILD, DATA, REPO  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

DUMP = BUILD / "src" / "cli" / "spfy_dump_voice.exe"
OUT = DATA / "vb_vin_diphones.json"
SILENCE = {"pau", "xx", ""}


def vin_path(voice):
    return REPO / "en-US" / voice / f"{voice}.vin"


def unit_rows(voice):
    """(file_idx, local_pos_ms, phone) for every unit in the VIN."""
    r = subprocess.run([str(DUMP), "--index", str(vin_path(voice))],
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace")
    rows = []
    for line in r.stdout.splitlines():
        if not line or line.startswith("#"):
            continue
        f = line.split("\t")
        if len(f) < 5:
            continue
        try:
            rows.append((int(f[1]), int(f[2]), f[4]))
        except ValueError:
            continue
    if not rows:
        raise SystemExit(f"no units parsed for {voice}; is {DUMP} present?")
    return rows


def inventory(voice):
    """Phone counts and lp-adjacent pair counts for one shipped voice."""
    by_file = {}
    for fidx, lp, ph in unit_rows(voice):
        by_file.setdefault(fidx, []).append((lp, ph))

    phones, pairs = Counter(), Counter()
    for fidx, items in by_file.items():
        items.sort()
        # Collapse the L/R half-phone pair back to one phone before taking
        # adjacency, or every phone would score a spurious self-pair.
        seq = []
        for lp, ph in items:
            if not seq or seq[-1] != ph:
                seq.append(ph)
        for ph in seq:
            if ph not in SILENCE:
                phones[ph] += 1
        for a, b in zip(seq, seq[1:]):
            if a not in SILENCE and b not in SILENCE:
                pairs[(a, b)] += 1
    return by_file, phones, pairs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", action="append", default=None)
    a = ap.parse_args()
    voices = a.voice or ["jill", "tom"]

    out = {}
    for v in voices:
        if not vin_path(v).is_file():
            print(f"  skip {v}: {vin_path(v)} not found")
            continue
        by_file, phones, pairs = inventory(v)
        out[v] = {
            "recordings": len(by_file),
            "phones": sum(phones.values()),
            "distinct_phones": len(phones),
            "pairs": sum(pairs.values()),
            "distinct_pairs": len(pairs),
            "phone_counts": dict(phones),
            "pair_counts": {f"{x}-{y}": c for (x, y), c in pairs.items()},
        }
        print(f"{v}")
        print(f"  recordings        {len(by_file):,}")
        print(f"  speech phones     {sum(phones.values()):,}  "
              f"({len(phones)} distinct)")
        print(f"  adjacent pairs    {sum(pairs.values()):,}  "
              f"({len(pairs):,} DISTINCT)")
        thin = sorted(pairs.items(), key=lambda kv: kv[1])[:6]
        print("  rarest pairs:     " +
              ", ".join(f"{x}-{y}:{c}" for (x, y), c in thin))

    OUT.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(f"\nwrote {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
