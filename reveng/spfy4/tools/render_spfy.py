#!/usr/bin/env python3
"""
Pass 2 — render each target's canonical text with spfy Tom.

Synthesizes `targets.pattern` (the representative cue text) through
spfy_synth.exe with the Tom voice → data/spfy/<slug>.wav (8 kHz s16). The diff
driver upsamples + trims these to compare against the Speechify-4 reference
clips. Only `cue` targets are rendered by default — their reference clips ARE
the full cue, so the synth text matches the audio (seed targets are substrings
of long variable cues and can't be contour-aligned).

Usage:
    python render_spfy.py                 # render all cue targets
    python render_spfy.py --all-kinds     # also render seed targets
    python render_spfy.py --force         # re-render existing
"""
import argparse
import sqlite3
import subprocess

import config

SPFY_DIR = config.DATA_DIR / "spfy"


def synth(text, out_path):
    cmd = [str(config.SPFY_EXE), str(config.TOM_VIN), str(config.TOM_VDB),
           str(config.TOM_VCF), text, str(out_path)]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    return r.returncode == 0, (r.stderr or "").strip().splitlines()[-1:]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--all-kinds", action="store_true",
                    help="also render seed targets (not just cue)")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    if not config.SPFY_EXE.exists():
        raise SystemExit(f"spfy exe not found: {config.SPFY_EXE}")
    SPFY_DIR.mkdir(parents=True, exist_ok=True)

    con = sqlite3.connect(config.DB_PATH)
    q = "SELECT slug, kind, pattern FROM targets"
    if not args.all_kinds:
        q += " WHERE kind='cue'"
    q += " ORDER BY count DESC"
    targets = con.execute(q).fetchall()
    print(f"Rendering {len(targets)} targets with spfy Tom")

    ok = 0
    for slug, kind, pattern in targets:
        out = SPFY_DIR / f"{slug}.wav"
        if out.exists() and not args.force:
            ok += 1
            continue
        good, tail = synth(pattern, out)
        if good and out.exists():
            ok += 1
            print(f"  [{slug}] OK  <- {pattern[:60]!r}")
        else:
            print(f"  [{slug}] FAIL  {tail}")
    con.close()
    print(f"\n{ok}/{len(targets)} rendered -> {SPFY_DIR}")


if __name__ == "__main__":
    main()
