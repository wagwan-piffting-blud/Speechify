#!/usr/bin/env python3
"""Check the render set before committing hours to alignment.

MFA on 78k files is a multi-hour run, and every failure mode below is silent:
it will happily align an empty label, guess a pronunciation for a word missing
from the dictionary, and emit a TextGrid for a 44-byte WAV. All three produce
TextGrids that look fine and describe nothing.

Four things are checked, each of which has already bitten this corpus:

  empty wav       `hmm` and `hmmm` render a header and no samples
  runaway wav     `Say laverdiere again.` renders 66.8 s from 32 units
  empty label     an FE that returned nothing
  OOV word        a label word with no dictionary entry -> MFA guesses

Nothing is deleted. The exclusion list is written for the build to read.

    python vb_preflight.py
"""
import argparse
import json
import os
import struct
import sys
import wave
from collections import Counter
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))

from paths import DATA, REPO  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

DEFAULT_DIR = REPO / "reveng" / "en-US" / "jillrt" / "output" / "render"
DICT = DATA / "vb_jill.dict"
OUT = DATA / "vb_preflight.json"

# A carrier is ~1.3 s and the longest sensible product sentence is a few
# seconds. Anything past this is the engine's duration blow-up, not speech.
MAX_SEC = 20.0
MIN_SEC = 0.15


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=str(DEFAULT_DIR))
    ap.add_argument("--show", type=int, default=6)
    ap.add_argument("--quarantine", action="store_true",
                    help="move flagged renders to ../render_excluded/ so the "
                         "aligner never sees them")
    a = ap.parse_args()

    d = Path(a.dir)
    entries = set()
    if DICT.is_file():
        for line in DICT.read_text(encoding="utf-8").splitlines():
            if line.strip():
                entries.add(line.split("\t", 1)[0])
        print(f"dictionary {DICT.name}: {len(entries):,} words")
    else:
        print(f"⚠ no dictionary at {DICT}; OOV check skipped")

    wavs = sorted(d.glob("*.wav"))
    print(f"{len(wavs):,} renders in {d}")

    bad, kinds, samples = {}, Counter(), {}
    oov = Counter()
    for w in wavs:
        stem = w.stem
        why = None
        try:
            with wave.open(str(w)) as fh:
                sec = fh.getnframes() / float(fh.getframerate() or 8000)
        except (wave.Error, EOFError, struct.error):
            sec = 0.0
        if sec < MIN_SEC:
            why = "empty-or-tiny-wav"
        elif sec > MAX_SEC:
            why = "runaway-wav"

        lab = w.with_suffix(".lab")
        text = (lab.read_text(encoding="utf-8", errors="replace").strip()
                if lab.is_file() else "")
        if not text:
            why = why or "empty-label"
        elif entries:
            miss = [t for t in text.split() if t not in entries]
            if miss:
                why = why or "oov-word"
                for t in miss:
                    oov[t] += 1

        if why:
            bad[stem] = why
            kinds[why] += 1
            samples.setdefault(why, []).append(f"{stem}  {sec:5.2f}s  {text[:60]}")

    print(f"\n{len(bad):,} flagged ({100.0*len(bad)/max(len(wavs),1):.2f}%)")
    for why, c in kinds.most_common():
        print(f"\n  {why}  {c:,}")
        for s in samples[why][:a.show]:
            print(f"    {s}")
    if oov:
        print(f"\n  distinct OOV words: {len(oov):,}  "
              f"most common: {[w for w, _ in oov.most_common(8)]}")

    OUT.write_text(json.dumps({"dir": str(d), "n": len(wavs),
                               "exclude": bad, "reasons": dict(kinds)},
                              indent=1), encoding="utf-8")
    print(f"\nwrote {OUT}")
    print(f"  {len(wavs)-len(bad):,} renders are clean to align")

    if a.quarantine and bad:
        # ⚠ Moving these by hand does not stick: vb_render.py fills any
        # manifest row that has no wav, so the next render run recreates them.
        # Quarantine is therefore a STEP THAT RUNS BEFORE EACH ALIGNMENT, not
        # a one-off tidy-up, which is why it lives in the tool.
        x = d.parent / "render_excluded"
        x.mkdir(parents=True, exist_ok=True)
        n = 0
        for stem in bad:
            for ext in (".wav", ".lab", ".fe"):
                p = d / (stem + ext)
                if p.is_file():
                    p.replace(x / (stem + ext))
                    n += 1
        print(f"  quarantined {len(bad)} renders ({n} files) -> {x}")
    elif bad:
        print("  re-run with --quarantine to move them out before aligning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
