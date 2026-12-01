#!/usr/bin/env python3
"""Rewrite every .lab to the words the engine SPOKE, not the text we fed it.

The first pass here labelled each render with its input text and it was wrong
in a way that would have poisoned the whole build. The engine's front end
rewrites before it speaks:

    "Lows in the mid 30s."          ->  lows in the mid thirty s
    "West winds 10 to 15 mph."      ->  west winds ten to fifteen mph
                                        ...and `mph` is spoken E-M-P-H

A forced aligner handed the ORIGINAL text is being told the audio contains
words it does not contain. It will not refuse; it will distribute the error
across the neighbouring boundaries and hand back a confident, wrong
segmentation, and every unit cut from it inherits that. Measured on the
400-file ground-truth set, 153 of 200 prose renders could not even be scored
because the word counts disagreed.

The engine will say exactly what it did, so ask it.

    python vb_relabel.py <dir> [<dir> ...]
"""
import argparse
import os
import sys
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

import vb_fe  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def canonical_pass(a):
    """Write .lab from the CANONICAL .txt, keeping the engine's phones.

    ⚠ The old path read the .lab as its own input and asked the FE about it,
    so a second run fed FE output back through the FE. Starting from .txt
    every time makes the step idempotent as well as correct.
    """
    from vb_fesrc import source_groups, tagged_bodies

    if not (a.vin and a.vdb and a.vcf):
        print("--canonical needs --vin, --vdb and --vcf", file=sys.stderr)
        return 2
    for d in a.dirs:
        d = Path(d)
        txts = sorted(d.glob("*.txt"))
        if not txts:
            print(f"{d}: no .txt files")
            continue
        texts = [p.read_text(encoding="utf-8", errors="replace").strip()
                 for p in txts]
        print(f"{d}: {len(txts):,} labels <- canonical .txt "
              f"({a.workers} workers)")
        bodies = tagged_bodies(texts, a.vin, a.vdb, a.vcf, a.workers)
        changed = empty = ours = 0
        for p, text, body in zip(txts, texts, bodies):
            if not body:
                empty += 1
                continue
            groups = source_groups(body, text)
            if not groups:
                empty += 1
                continue
            new = " ".join(w for w, _ph in groups)
            lab = p.with_suffix(".lab")
            old = (lab.read_text(encoding="utf-8", errors="replace").strip()
                   if lab.is_file() else "")
            ours += sum(1 for w, _ph in groups
                        if w.lower() in text.lower().split()
                        or w.lower() in [t.strip(".,;:!?\"'()").lower()
                                         for t in text.split()])
            if new != old:
                lab.write_text(new, encoding="utf-8")
                changed += 1
        print(f"  rewritten {changed:,}   unchanged "
              f"{len(txts)-changed-empty:,}   FE returned nothing {empty:,}")
        if empty:
            print("  ⚠ empty results are left ALONE, not blanked -- a silent "
                  "empty label would align to anything")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dirs", nargs="+")
    ap.add_argument("--workers", type=int,
                    default=min(24, os.cpu_count() or 4))
    ap.add_argument("--fe", action="store_true",
                    help="read the synth's captured <stem>.fe sidecars -- the "
                         "only source that matches the rendered audio")
    ap.add_argument("--vcf", default=None,
                    help="voice VCF naming the FE image; without it the "
                         "default FE is used, which tokenises differently")
    ap.add_argument("--canonical", action="store_true",
                    help="⭐ label with OUR words carrying the ENGINE's "
                         "phones. Reads <stem>.txt, not the .lab, and writes "
                         "the source spelling wherever our token is "
                         "alphabetic -- `skies` not `skys`, `seasonably` not "
                         "`seasonablely`, `mph` not `miles per hour`. Numbers "
                         "and dotted abbreviations keep the FE's expansion, "
                         "because `51` really is two spoken words and a "
                         "dictionary key of `29.85` is at the mercy of MFA's "
                         "punctuation handling. Requires --vin/--vdb/--vcf")
    ap.add_argument("--vin", default=None)
    ap.add_argument("--vdb", default=None)
    a = ap.parse_args()

    if a.canonical:
        return canonical_pass(a)

    for d in a.dirs:
        d = Path(d)
        labs = sorted(d.glob("*.lab"))
        if not labs:
            print(f"{d}: no .lab files")
            continue
        texts = [p.read_text(encoding="utf-8", errors="replace").strip()
                 for p in labs]
        if a.fe:
            # The .fe sidecar is the synth's OWN tagged line for this exact
            # render. Nothing else describes the audio this precisely.
            print(f"{d}: {len(labs):,} labels <- .fe sidecars")
            spoken = []
            for p in labs:
                s = p.with_suffix(".fe")
                spoken.append(vb_fe.parse_words(
                    s.read_text(encoding="utf-8", errors="replace"))
                    if s.is_file() else [])
        else:
            print(f"{d}: {len(labs):,} labels -> asking the FE ...")
            spoken = vb_fe.spoken_words(texts, workers=a.workers, vcf=a.vcf)

        changed = empty = 0
        for p, old, words in zip(labs, texts, spoken):
            if not words:
                empty += 1
                continue
            new = " ".join(words)
            if new != old:
                p.write_text(new, encoding="utf-8")
                changed += 1
        print(f"  rewritten {changed:,}   unchanged "
              f"{len(labs)-changed-empty:,}   FE returned nothing {empty:,}")
        if empty:
            print("  ⚠ empty results are left ALONE, not blanked -- a silent "
                  "empty label would align to anything")
    return 0


if __name__ == "__main__":
    sys.exit(main())
