"""Early go/no-go on the pitch-shifted bank: does the shift reach the render?

The batch premise is that WORLD-shifting a reference by +/-4 st moves the
StyleTTS2 output by roughly the same amount. That was measured on the UNSHIFTED
bank (slope +0.795) and assumed to hold for shifted references. It has never
been measured on them, and if it does not hold the batch is 5,040 renders of
one register and the hour spent is wasted.

⭐ This runs on whatever is already on disk. It does not need complete lines,
so it answers the question long before the batch finishes.

THE CONTROL, and it can fail: the five references derived from one original
clip are the SAME recording, same speaker, same room -- only F0 differs. So the
comparison is PAIRED WITHIN CLIP: median output F0 of that clip's +4 renders
minus its -4 renders. Text differs between the two arms, but it is averaged over
tens of lines per arm, and any residual text effect is not correlated with the
shift tag. If the dial is real every clip shows a positive delta; a sign test
over clips gives the p-value. A flat or sign-inconsistent result means the model
ignored the shift and the render batch should be killed rather than finished.
"""
import argparse
import collections
import glob
import os
import re
import sys

import numpy as np
from concurrent.futures import ProcessPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from check_pitch_batch import stats  # noqa: E402

TAG = re.compile(r"__([mp])(\d+)$")


def shift_of(ref_stem):
    """Semitones the reference was shifted, from its filename tag."""
    m = TAG.search(ref_stem)
    if not m:
        return 0.0
    v = float(m.group(2))
    return -v if m.group(1) == "m" else v


def clip_of(ref_stem):
    """The original clip a reference came from, shift tag removed."""
    return TAG.sub("", ref_stem)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--wavs", default=r"/home/wags/ctmp/st2_pitch2/wavs")
    ap.add_argument("--plan", default=r"/home/wags/ctmp/st2_pitch2/plan.tsv")
    ap.add_argument("--bank", default=r"/home/wags/ctmp/donna_refshift")
    ap.add_argument("--workers", type=int, default=20)
    a = ap.parse_args()

    ref_of = {}
    for ln in open(a.plan, encoding="utf-8"):
        f = ln.rstrip("\n").split("\t")
        if len(f) >= 3 and f[0] != "stem":
            ref_of[f[0]] = f[1][:-4] if f[1].endswith(".wav") else f[1]

    paths = sorted(glob.glob(os.path.join(a.wavs, "*.wav")))
    have = [p for p in paths if os.path.basename(p)[:-4] in ref_of]
    print(f"{len(have):,} rendered wav on disk carry a plan entry "
          f"({len(ref_of):,} planned)")
    if len(have) < 100:
        print("too few renders to decide; wait and re-run")
        return 1

    used = sorted({ref_of[os.path.basename(p)[:-4]] for p in have})
    refp = [os.path.join(a.bank, r + ".wav") for r in used]
    print(f"{len(used)} distinct references used so far, from "
          f"{len({clip_of(r) for r in used})} original clips")

    with ProcessPoolExecutor(max_workers=a.workers) as ex:
        rmeas = {}
        for (name, _d, med, _r) in ex.map(stats, refp, chunksize=2):
            if med:
                rmeas[name[:-4]] = med
        omeas = {}
        for (name, _d, med, _r) in ex.map(stats, have, chunksize=8):
            if med:
                omeas[name[:-4]] = med

    print(f"{len(rmeas)}/{len(used)} references and "
          f"{len(omeas):,}/{len(have):,} renders are usably voiced")

    # ---- the paired within-clip control -------------------------------
    by = collections.defaultdict(lambda: collections.defaultdict(list))
    for stem, of0 in omeas.items():
        r = ref_of[stem]
        by[clip_of(r)][shift_of(r)].append(of0)

    print(f"\n{'clip':<34}{'-4':>8}{'-2':>8}{'0':>8}{'+2':>8}{'+4':>8}"
          f"{'p4-m4':>9}")
    deltas, mono = [], 0
    n_clip = 0
    for clip in sorted(by):
        arms = by[clip]
        cells = []
        for st in (-4.0, -2.0, 0.0, 2.0, 4.0):
            v = arms.get(st)
            cells.append(np.median(v) if v and len(v) >= 3 else None)
        if cells[0] is None or cells[4] is None:
            continue
        n_clip += 1
        d = 12 * np.log2(cells[4] / cells[0])
        deltas.append(d)
        seen = [c for c in cells if c is not None]
        if all(seen[i] <= seen[i + 1] for i in range(len(seen) - 1)):
            mono += 1
        row = "".join(f"{c:>8.1f}" if c is not None else f"{'--':>8}"
                      for c in cells)
        print(f"{clip[:33]:<34}{row}{d:>9.2f}")

    if n_clip < 3:
        print(f"\nonly {n_clip} clips have both a -4 and a +4 arm with >=3 "
              f"renders each; wait for more and re-run")
        return 1

    d = np.array(deltas)
    pos = int((d > 0).sum())
    # exact two-sided sign test
    from math import comb
    n = len(d)
    k = max(pos, n - pos)
    p = min(1.0, 2.0 * sum(comb(n, i) for i in range(k, n + 1)) / 2.0 ** n)
    print(f"\n⭐ PAIRED WITHIN-CLIP  +4 minus -4, over {n} clips")
    print(f"   median {np.median(d):+.2f} st   mean {d.mean():+.2f} st   "
          f"range {d.min():+.2f} to {d.max():+.2f}")
    print(f"   positive in {pos}/{n} clips   sign test p = {p:.4f}")
    print(f"   monotone across all five arms in {mono}/{n_clip} clips")
    print(f"   the reference moved 8.00 st, so transfer = "
          f"{np.median(d) / 8.0:+.3f} st per st")

    # ---- pooled regression, for comparison with the unshifted +0.795 ----
    x, y = [], []
    for stem, of0 in omeas.items():
        rf = rmeas.get(ref_of[stem])
        if rf:
            x.append(12 * np.log2(rf))
            y.append(12 * np.log2(of0))
    x, y = np.array(x), np.array(y)
    x -= x.mean()
    y -= y.mean()
    slope = float(np.polyfit(x, y, 1)[0])
    r = float(np.corrcoef(x, y)[0, 1])
    print(f"\npooled over {len(x):,} renders: slope {slope:+.3f} st per st, "
          f"r = {r:+.3f}   (unshifted bank measured +0.795)")
    print(f"reference F0 actually spans "
          f"{x.max() - x.min():.2f} st, output spans {y.max() - y.min():.2f} st")

    if np.median(d) < 1.5 or pos < 0.75 * n:
        print("\n⛔ THE DIAL DID NOT TRANSFER. Kill the render and rethink "
              "the bank before spending the hour.")
        return 2
    print("\n✅ the shifted bank moves the render. Let the batch finish.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
