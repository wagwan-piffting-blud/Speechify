#!/usr/bin/env python3
"""THE COPY TEST: hand the voice a sentence it already owns, verbatim.

Every real recording in the corpus is a complete, contiguous, correctly-read
take of its own text. Render that same text and the DP is being asked the
easiest question it will ever face -- there exists a path through the inventory
that is one unbroken read of the answer, with zero joins and zero substitutions.

So the fraction of slots the DP actually takes FROM THAT RECORDING is a
measurement of how well selection can do when the material is perfect. It needs
no vendor reference to interpret: 100% means the DP found the right answer,
and anything well below means it is passing over a verbatim match in favour of
units assembled from elsewhere -- a failure that happens INSIDE words, which is
where the ear has repeatedly said the defect lives while every seam instrument
came back clean.

⚠ Not every slot CAN come from the source: the FE may realise a word
differently than the aligner labelled it, and the recording's own units are
subject to the same duration floor and gating as any other. So the number is
read as a distribution across many recordings, and the run of consecutive
in-source slots is reported beside it -- one 40-slot run is a different voice
from forty 1-slot hits.

    py vb_copytest.py --voice /home/wags/ctmp/crsmara_st2Cd --stems 12
"""
import argparse
import os
import re
import subprocess
import sys
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)
from vb_stemclass import stem_is_synth  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

AUDIO = (r"/home/wags/Documents/Speechify/reveng/en-US/donnast2"
         r"/output/audio")
WHY = os.path.join(HERE, "vb_whyslot.py")
ROW = re.compile(r"^\s*(\d+)\s+(\S+)\s+(\d+)\s+(\d+)\s+(\S+)\s+(\S+)\s+"
                 r"(-?\d+)\s+(\d+)\s+(\d+)/(\d+)\s+(\S+)")


def slots(voice, text):
    r = subprocess.run([sys.executable, WHY, voice, "--text", text],
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace")
    out = []
    for line in (r.stdout + r.stderr).splitlines():
        m = ROW.match(line)
        if m:
            out.append({"slot": int(m.group(1)), "req": m.group(2),
                        "pool": int(m.group(3)), "uid": int(m.group(4)),
                        "k": int(m.group(9)), "run": int(m.group(10)),
                        "rec": m.group(11)})
    return out


def base_rec(name):
    """`stem~7` and `stem` are the same recording; chunks are an artefact."""
    return name.split("~", 1)[0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", required=True, help="REGISTERED voice name")
    ap.add_argument("--audio", default=AUDIO)
    ap.add_argument("--stems", type=int, default=12)
    ap.add_argument("--max-sec", type=float, default=25.0)
    ap.add_argument("--only", default=None)
    ap.add_argument("--workers", type=int, default=8)
    a = ap.parse_args()

    aud = Path(a.audio)
    if a.only:
        stems = [s.strip() for s in a.only.split(",") if s.strip()]
    else:
        cand = []
        for p in sorted(aud.glob("*.wav")):
            if stem_is_synth(p.stem):
                continue
            w = wave.open(str(p))
            sec = w.getnframes() / float(w.getframerate())
            if sec <= a.max_sec:
                cand.append((sec, p.stem))
        cand.sort()
        step = max(1, len(cand) // a.stems)
        stems = [s for _sec, s in cand[::step][:a.stems]]

    print(f"voice {a.voice}   {len(stems)} recordings, each given its OWN text")
    print("'in-source' = the slot was served by the very recording the text "
          "was transcribed from\n")

    def one(stem):
        txt = (aud / f"{stem}.txt").read_text(encoding="utf-8",
                                              errors="replace").strip()
        return stem, slots(a.voice, txt)

    rows = []
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        for stem, sl in ex.map(one, stems):
            if not sl:
                print(f"  {stem}: no slots parsed")
                continue
            hit = np.array([base_rec(s["rec"]) == stem for s in sl])
            runs, cur = [], 0
            for h in hit:
                if h:
                    cur += 1
                elif cur:
                    runs.append(cur)
                    cur = 0
            if cur:
                runs.append(cur)
            nrec = len({base_rec(s["rec"]) for s in sl})
            rows.append((stem, len(sl), hit.mean(), max(runs) if runs else 0,
                         len(runs), nrec))

    print(f"{'stem':<32}{'slots':>7}{'in-source':>11}{'longest run':>13}"
          f"{'runs':>6}{'sources':>9}")
    for stem, n, frac, longest, nruns, nrec in rows:
        print(f"{stem:<32}{n:>7}{100 * frac:>10.1f}%{longest:>13}"
              f"{nruns:>6}{nrec:>9}")

    if rows:
        f = np.array([r[2] for r in rows])
        lo = np.array([r[3] for r in rows], float)
        ns = np.array([r[5] for r in rows], float)
        n = np.array([r[1] for r in rows], float)
        print(f"\nmedian in-source {100 * np.median(f):.1f}%   "
              f"median longest run {np.median(lo):.0f} slots of "
              f"{np.median(n):.0f}   median distinct sources "
              f"{np.median(ns):.0f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
