"""Did vb_f0's auto range clip the high registers off the pitch batch?

`estimate_range` anchors on the wide pass's 10th percentile and sets the ceiling
at anchor * 1.7. On a single-register corpus that is a sound way to exclude the
octave-doubled mode. On THIS batch it announced 70..168 Hz over audio whose
measured median is 175 Hz and whose p95 is 218 -- the ceiling sits below the
middle of the distribution, and every render above it can only be tracked by
being pushed down.

⛔ If that happened the batch is worse than useless for the f0 arms: the stored
tracks would say the high registers are the same pitch as the low ones, which is
precisely the flatness this batch exists to remove, reintroduced downstream of
the fix.

THE CONTROL, and it can fail: the acoustic median from an INDEPENDENT tracker
(the autocorrelation one in check_pitch_batch, which searches 75..343 Hz and
knows nothing about vb_f0's range) is the reference. Renders are then split by
whether their acoustic pitch sits above or below the announced ceiling. Under
the null -- no clipping -- the stored-minus-acoustic error is the same in both
groups. Under clipping the above-ceiling group is dragged negative and the
below-ceiling group is not, which is a difference no amount of tracker
disagreement produces on its own.
"""
import argparse
import glob
import os
import sys

import numpy as np
from concurrent.futures import ProcessPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from check_pitch_batch import stats  # noqa: E402


def f0_median(path):
    """Median of the voiced frames stored in a .f0 sidecar.

    The sidecar is raw uint8, one byte per 1 ms frame, value = Hz, 0 =
    unvoiced (`vb_f0.to_bytes`). Not text.
    """
    v = np.frombuffer(open(path, "rb").read(), dtype=np.uint8)
    v = v[v > 0]
    return ((os.path.basename(path)[:-3], float(np.median(v)))
            if v.size >= 40 else None)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=r"/home/wags/ctmp/st2_pitch2/staged")
    ap.add_argument("--ceiling", type=float, default=167.6,
                    help="the ceiling vb_f0 announced")
    ap.add_argument("--n", type=int, default=1200)
    ap.add_argument("--workers", type=int, default=20)
    a = ap.parse_args()

    f0s = sorted(glob.glob(os.path.join(a.dir, "*.f0")))
    if not f0s:
        print(f"no .f0 under {a.dir}")
        return 1
    step = max(1, len(f0s) // a.n)
    pick = f0s[::step][:a.n]
    wavs = [p[:-3] + ".wav" for p in pick]
    print(f"{len(f0s):,} .f0 on disk, checking {len(pick):,}")

    with ProcessPoolExecutor(max_workers=a.workers) as ex:
        stored = dict(r for r in ex.map(f0_median, pick, chunksize=8) if r)
        acou = {}
        for (name, _d, med, _r) in ex.map(stats, wavs, chunksize=8):
            if med:
                acou[name[:-4]] = med

    rows = [(s, acou[s], stored[s]) for s in stored if s in acou]
    if len(rows) < 50:
        print(f"only {len(rows)} stems measured both ways")
        return 1
    ac = np.array([r[1] for r in rows])
    st = np.array([r[2] for r in rows])
    err = 12 * np.log2(st / ac)

    print(f"\nacoustic  p5 {np.percentile(ac, 5):.1f}  p50 "
          f"{np.median(ac):.1f}  p95 {np.percentile(ac, 95):.1f} Hz")
    print(f"stored    p5 {np.percentile(st, 5):.1f}  p50 "
          f"{np.median(st):.1f}  p95 {np.percentile(st, 95):.1f} Hz")
    print(f"stored above the {a.ceiling:.0f} Hz ceiling: "
          f"{100.0 * (st > a.ceiling).mean():.1f}% of tracks")

    hi = ac > a.ceiling
    lo = ~hi
    print(f"\n⭐ THE CONTROL  stored minus acoustic, in semitones")
    print(f"   acoustically BELOW the ceiling  n={lo.sum():<5} "
          f"median {np.median(err[lo]):+.2f} st")
    print(f"   acoustically ABOVE the ceiling  n={hi.sum():<5} "
          f"median {np.median(err[hi]):+.2f} st")
    if hi.sum() < 20 or lo.sum() < 20:
        print("   one group is too small to compare; widen --n")
        return 1
    gap = float(np.median(err[hi]) - np.median(err[lo]))
    print(f"   difference {gap:+.2f} st")

    from scipy.stats import mannwhitneyu
    u, p = mannwhitneyu(err[hi], err[lo], alternative="less")
    print(f"   Mann-Whitney (above is lower) p = {p:.3g}")

    if gap < -0.5 and p < 0.01:
        print(f"\n⛔ CLIPPED. The high registers are stored flatter than they "
              f"sound.\n   Re-run vb_f0 with an explicit range that covers "
              f"the batch.")
        return 2
    print("\n✅ no ceiling effect: the stored tracks follow the audio in both "
          "groups.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
