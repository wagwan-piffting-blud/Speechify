"""Long-form TIMING structure, S3-era vs S4-era. Channel-invariant by design.

Everything acoustic is confounded: clean synth vs off-air is 100% separable
(channel_validate.py), so no spectral or F0 comparison against these
references can be trusted. Timing is the exception -- a transmitter, tape or
codec does not move a word or lengthen a pause.

The earlier n=4 listening test and the n=488 metric sweep both used SHORT
matched-wording fragments ("Tonight, partly cloudy."), which is the material
where two concatenative engines have the least room to differ -- no phrasing
decisions, no pause plan. Communities identify S4 from BULLETINS. So this
looks at structure across whole broadcasts instead:

  * inter-cue gap distribution      -- the pause plan
  * cue duration + chunk length     -- how the engine phrases
  * speaking rate (chars/second)    -- rate, independent of chain

Caveat recorded up front: cue boundaries come from the SRT transcription, so
they reflect real pauses only if the transcript was VAD/ASR-derived. The gap
distribution itself tells us which -- contiguous transcript segments cluster
at ~0 ms, real pauses spread out. That check runs first and is reported.

  python pause_structure.py [--min-cues 8]
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

import numpy as np

DB = Path(r"/home/wags/Documents/Speechify/reveng/spfy4/data/corpus.db")


def pctl(v, qs=(10, 25, 50, 75, 90)):
    return {q: float(np.percentile(v, q)) for q in qs}


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--min-cues", type=int, default=8,
                    help="only use files with at least this many Tom cues")
    args = ap.parse_args()

    db = sqlite3.connect(DB)
    rows = db.execute("""
        select audio_path, year, srt_index, start_ms, end_ms, dur_ms, text
          from cues
         where speaker='Tom' and year is not null
         order by audio_path, srt_index
    """).fetchall()

    by_file = {}
    for ap_, y, si, s, e, d, t in rows:
        by_file.setdefault((ap_, y), []).append((si, s, e, d, t))

    era = {"S3 (<=2007)": {"gap": [], "dur": [], "rate": [], "chunk": [],
                           "files": 0, "cues": 0},
           "S4 (>2007)": {"gap": [], "dur": [], "rate": [], "chunk": [],
                          "files": 0, "cues": 0}}

    for (ap_, y), cues in by_file.items():
        if len(cues) < args.min_cues:
            continue
        k = "S3 (<=2007)" if y <= 2007 else "S4 (>2007)"
        E = era[k]
        E["files"] += 1
        E["cues"] += len(cues)
        cues.sort(key=lambda c: c[1])
        for i, (si, s, e, d, t) in enumerate(cues):
            if d and d > 0:
                E["dur"].append(d)
                nch = len(t.strip())
                if nch >= 8:
                    E["rate"].append(1000.0 * nch / d)
                    E["chunk"].append(nch)
            if i + 1 < len(cues):
                g = cues[i + 1][1] - e
                if -200 <= g <= 8000:
                    E["gap"].append(g)

    print("=== sanity: are cue boundaries real pauses or contiguous "
          "transcript segments? ===")
    for k, E in era.items():
        g = np.array(E["gap"], dtype=float)
        if g.size == 0:
            continue
        near0 = 100.0 * np.mean(np.abs(g) < 60)
        print(f"  {k}: {g.size:6d} gaps, {near0:5.1f}% within +-60 ms of zero")
    print("  (a high near-zero share means the transcript is contiguous and "
          "gaps are NOT a pause plan)")

    print(f"\n{'':>14} {'files':>6} {'cues':>7} | "
          f"{'gap p25':>8} {'p50':>7} {'p75':>7} {'p90':>7} | "
          f"{'dur p50':>8} {'rate p50':>9} {'chunk p50':>10}")
    print("-" * 100)
    for k, E in era.items():
        if not E["gap"]:
            continue
        g = pctl(np.array(E["gap"], float))
        d = float(np.median(E["dur"]))
        r = float(np.median(E["rate"])) if E["rate"] else float("nan")
        c = float(np.median(E["chunk"])) if E["chunk"] else float("nan")
        print(f"{k:>14} {E['files']:>6} {E['cues']:>7} | "
              f"{g[25]:>8.0f} {g[50]:>7.0f} {g[75]:>7.0f} {g[90]:>7.0f} | "
              f"{d:>8.0f} {r:>9.2f} {c:>10.0f}")

    a = era["S3 (<=2007)"]
    b = era["S4 (>2007)"]
    if a["gap"] and b["gap"]:
        ga, gb = np.array(a["gap"], float), np.array(b["gap"], float)
        ra, rb = np.array(a["rate"], float), np.array(b["rate"], float)
        da, dbb = np.array(a["dur"], float), np.array(b["dur"], float)
        print("\n=== S4 - S3 ===")

        def cmp(nm, x, yv, unit):
            mx, my = np.median(x), np.median(yv)
            iqr = 0.5 * ((np.percentile(x, 75) - np.percentile(x, 25)) +
                         (np.percentile(yv, 75) - np.percentile(yv, 25)))
            e = (my - mx) / iqr if iqr > 1e-9 else float("nan")
            print(f"  {nm:22s} {mx:8.1f} -> {my:8.1f} {unit}  "
                  f"delta {my-mx:+8.1f}  (e={e:+.2f})")
        cmp("inter-cue gap", ga, gb, "ms")
        cmp("cue duration", da, dbb, "ms")
        cmp("speaking rate", ra, rb, "ch/s")
        print("\n  e = median shift / pooled IQR. |e|<0.3 weak, >0.5 notable.")

        print("\n=== gap histogram (share of gaps in each band) ===")
        edges = [0, 100, 200, 300, 500, 800, 1200, 2000, 8000]
        print(f"  {'band ms':>12} {'S3 %':>7} {'S4 %':>7}")
        for lo, hi in zip(edges[:-1], edges[1:]):
            pa = 100.0 * np.mean((ga >= lo) & (ga < hi))
            pb = 100.0 * np.mean((gb >= lo) & (gb < hi))
            print(f"  {lo:5d}-{hi:5d} {pa:>7.1f} {pb:>7.1f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
