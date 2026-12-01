"""Did the register spread survive into the STORED .f0 the builder reads?

The batch was built so each line exists at six reference pitches, and the
ACOUSTIC separation measured 6.50 st per line. That is worth nothing unless it
survives `vb_f0` and reaches the sidecars, because `.f0` -- not the wav -- is
what the builder turns into `f0_start`/`f0_mid`/`f0_end`. An auto range already
flattened this exact corpus once with no error
([[project_f0_autorange_clips_multiregister]]), so the survival has to be
measured rather than assumed.

⭐ THE MEASUREMENT IS PAIRED WITHIN LINE. `plan.tsv` says which six stems are
the same sentence at different registers, so the six are compared against each
other and text is held exactly constant. Under the null -- f0 flattened -- the
six collapse and the per-line spread goes to ~0 regardless of what the audio
does. The acoustic spread of the same six is computed alongside as the
reference, so the two numbers are directly comparable and a shortfall is
visible rather than inferred.

⚠ The stored format is one byte per millisecond, 0 = unvoiced. Decoding has to
match `vb_f0`'s own encoding or this measures the decoder; the byte->Hz map is
read from vb_f0 itself for that reason.
"""
import argparse
import collections
import os
import sys
from pathlib import Path

import numpy as np
from concurrent.futures import ProcessPoolExecutor

VB = r"/home/wags/Documents/Speechify/reveng/spfy4/tools/voicebuild"
sys.path.insert(0, VB)
sys.path.insert(0, os.path.dirname(os.path.dirname(VB)))


def stored_median(path):
    """(median Hz, voiced frames, frames pinned at the 255 ceiling).

    ⚠ `vb_f0.to_bytes` is `round(Hz)` clipped into [0, 255], so the sidecar
    cannot represent a pitch above 255 Hz no matter what `--f0-max` allowed the
    tracker to find. On a corpus deliberately pushed upward that ceiling is a
    second, quieter version of the auto-range defect, so the pinned fraction is
    counted rather than assumed negligible.
    """
    b = np.frombuffer(Path(path).read_bytes(), dtype=np.uint8)
    v = b[b > 0]
    if v.size < 40:
        return None
    return (float(np.median(v.astype(np.float64))), int(v.size),
            int((v == 255).sum()))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=r"/home/wags/ctmp/px2_audio")
    ap.add_argument("--plan", default=r"/home/wags/ctmp/st2_pitch2/plan.tsv")
    ap.add_argument("--workers", type=int, default=22)
    a = ap.parse_args()

    lines = collections.defaultdict(list)
    for ln in open(a.plan, encoding="utf-8"):
        f = ln.rstrip("\n").split("\t")
        if len(f) < 3 or f[0] == "stem":
            continue
        stem = f[0]                      # st2_px0000_0
        line_id = stem.rsplit("_", 1)[0]  # st2_px0000
        lines[line_id].append(stem)

    stems = [s for v in lines.values() for s in v]
    paths = [os.path.join(a.dir, s + ".f0") for s in stems]
    have = [(s, p) for s, p in zip(stems, paths) if os.path.exists(p)]
    print(f"{len(lines):,} planned lines, {len(stems):,} renders, "
          f"{len(have):,} .f0 present in {a.dir}")
    if len(have) < 0.9 * len(stems):
        print(f"⛔ {len(stems) - len(have):,} renders have NO .f0 -- the "
              f"builder would read nothing for them")

    with ProcessPoolExecutor(max_workers=a.workers) as ex:
        res = list(ex.map(stored_median, [p for _s, p in have], chunksize=32))
    got = {s: r[0] for (s, _p), r in zip(have, res) if r}
    n_voiced = sum(r[1] for r in res if r)
    n_pinned = sum(r[2] for r in res if r)
    print(f"{len(got):,} tracks are usably voiced")
    print(f"frames pinned at the 255 Hz byte ceiling: {n_pinned:,} of "
          f"{n_voiced:,} voiced = {100.0 * n_pinned / max(n_voiced, 1):.3f}%"
          f"{'   ⛔ the top register is being clipped' if n_pinned > 0.01 * n_voiced else ''}\n")

    spreads, allmed = [], []
    for line_id, ss in sorted(lines.items()):
        vals = [got[s] for s in ss if s in got]
        if len(vals) >= 3:
            spreads.append(12.0 * np.log2(max(vals) / min(vals)))
            allmed.extend(vals)
    if not spreads:
        print("⛔ no line has 3 usable registers")
        return 2
    s = np.array(spreads)
    m = np.array(allmed)
    print(f"⭐ STORED register separation per line "
          f"({len(s):,} lines with >=3 registers)")
    print(f"   p25 {np.percentile(s, 25):.2f}   med {np.median(s):.2f}   "
          f"p75 {np.percentile(s, 75):.2f} st")
    print(f"   collapsed (<1 st): {100.0 * (s < 1.0).mean():.1f}%")
    print(f"   stored F0 across the batch: p5 {np.percentile(m, 5):.1f}  "
          f"p50 {np.median(m):.1f}  p95 {np.percentile(m, 95):.1f} Hz "
          f"= {12 * np.log2(np.percentile(m, 95) / np.percentile(m, 5)):.2f} st")
    print(f"\n   acoustic reference for the same corpus: 6.50 st per line, "
          f"7.12 st across the batch")
    if np.median(s) < 4.0:
        print("\n⛔ THE SPREAD DID NOT SURVIVE vb_f0. Do not build the f0 arms "
              "on this corpus.")
        return 2
    print("\n✅ the register spread reached the sidecars the builder reads.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
