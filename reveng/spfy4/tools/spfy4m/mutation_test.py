"""Prove the selftest can FAIL.

Eight passing tests prove nothing on their own -- a test that cannot go red
is decoration. This deliberately breaks each primitive with a REALISTIC bug
(the kinds that actually reached conclusions in this project: unit errors,
inverted ratios, a forgotten normalisation step) and asserts the
corresponding test turns red.

If a mutation survives, that test is BLIND and must be strengthened before
anything is measured with it.

    python mutation_test.py
"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from spfy4m import core, selftest


def mut_silences_unit_bug(x, sr, **kw):
    """Realistic: return frame indices instead of seconds (ms/s confusion)."""
    out = _orig["silences"](x, sr, **kw)
    return [(a * 1.15, b * 1.15) for a, b in out]


def mut_fit_rate_inverted(ours, theirs, min_span=1.0):
    """Realistic: arguments swapped -- reports 1/k. This is exactly the class
    of error that made articulation look faster than it is."""
    return _orig["fit_rate"](theirs, ours, min_span=min_span)


def mut_clean_octaves_noop(f0, rms=None):
    """Realistic: cleaner wired up but never actually applied."""
    return np.asarray(f0, dtype=float).copy()


def mut_shape_distance_no_mean_removal(ours, theirs):
    """Realistic: forgetting the mean removal, so a pure LEVEL difference
    scores as a shape difference."""
    ours, theirs = np.asarray(ours, float), np.asarray(theirs, float)
    m = ~np.isnan(ours) & ~np.isnan(theirs) & (ours > 0) & (theirs > 0)
    if m.sum() < 8:
        return float("nan")
    a = 12.0 * np.log2(ours[m])
    b = 12.0 * np.log2(theirs[m])
    return float(np.sqrt(np.mean((a - b) ** 2)))


def mut_contour_norm_absolute(f0, t, t0, t1, n=24):
    """Realistic: sampling a FIXED absolute window instead of normalised
    time -- the duration confound this project has been bitten by."""
    step = 2.0 / n                     # fixed 2 s window, ignores t1
    out = []
    for k in range(n):
        m = (t >= t0 + k * step) & (t < t0 + (k + 1) * step) & (f0 > 0)
        out.append(float(np.median(f0[m])) if m.sum() >= 2 else np.nan)
    return np.array(out)


def mut_dtw_map_affine(a, b, band=200):
    """Realistic: 'the relationship is basically linear, so just scale it'.

    This is the exact shortcut the UID work nearly took when the crossfade
    loss looked like linear drift. A straight line through the endpoints is
    right on average and wrong everywhere a pause differs -- so the test must
    reject it, or a map that cannot see pauses would pass as a map.
    """
    n, m = len(a), len(b)
    return np.clip(np.rint(np.arange(n) * (m - 1) / max(n - 1, 1)
                           ).astype(np.int64), 0, m - 1)


def mut_dtw_slope_global(mapping, win=50):
    """Realistic: reporting the OVERALL slope at every position instead of a
    local one. Uniform-stretch and pause-difference then look identical,
    which is the distinction the S4 probe rests on."""
    mapping = np.asarray(mapping, dtype=float)
    n = len(mapping)
    k = (mapping[-1] - mapping[0]) / max(n - 1, 1)
    return np.full(n, k)


def mut_matched_rate_null_uses_chance(hits, n_perm=5000, seed=0):
    """Realistic: comparing to ANALYTIC chance instead of shuffling. That is
    what this null exists to replace -- it cannot see a per-row bias, so the
    row-biased control must slip through and the test must go red."""
    h = np.asarray(hits, dtype=float)
    diag = np.diag(h)
    ok = ~np.isnan(diag)
    real = float(np.mean(diag[ok])) if ok.any() else 0.0
    chance = float(np.nanmean(h))
    return {"real": real, "null_mean": chance, "null_hi": chance,
            "p": 0.0 if real > chance else 1.0, "n": int(ok.sum()),
            "n_perm": 0}


MUTATIONS = [
    ("dtw_map -> straight-line affine", "dtw_map",
     mut_dtw_map_affine, "dtw_recovers_known_warp"),
    ("dtw_slope -> global instead of local", "dtw_slope",
     mut_dtw_slope_global, "dtw_recovers_known_warp"),
    ("matched_rate_null -> analytic chance", "matched_rate_null",
     mut_matched_rate_null_uses_chance, "matched_rate_null_separates"),
    ("silences -> off-by-15% time unit", "silences",
     mut_silences_unit_bug, "silence_recovery"),
    ("fit_rate -> arguments inverted", "fit_rate",
     mut_fit_rate_inverted, "rate_recovery"),
    ("clean_octaves -> no-op", "clean_octaves",
     mut_clean_octaves_noop, "octave_cleaner"),
    ("shape_distance -> no mean removal", "shape_distance",
     mut_shape_distance_no_mean_removal, "shape_distance"),
    ("contour_norm -> absolute window", "contour_norm",
     mut_contour_norm_absolute, "contour_norm_duration_invariance"),
]

TESTS = {
    "dtw_recovers_known_warp": selftest.test_dtw_recovers_known_warp,
    "matched_rate_null_separates": selftest.test_matched_rate_null_separates,
    "silence_recovery": selftest.test_silence_recovery,
    "rate_recovery": selftest.test_rate_recovery,
    "octave_cleaner": selftest.test_octave_cleaner,
    "shape_distance": selftest.test_shape_distance,
    "contour_norm_duration_invariance":
        selftest.test_contour_norm_duration_invariance,
}

_orig = {}


def main():
    print("spfy4m mutation test -- can the selftest go red?")
    print("=" * 72)
    caught = 0
    for label, fname, mutant, testname in MUTATIONS:
        _orig[fname] = getattr(core, fname)
        setattr(core, fname, mutant)
        selftest._results.clear()
        try:
            ok = TESTS[testname]()
        except Exception:                             # noqa: BLE001
            ok = False                                # a crash is a red too
        finally:
            setattr(core, fname, _orig[fname])
        verdict = "CAUGHT" if not ok else "*** SURVIVED -- TEST IS BLIND ***"
        if not ok:
            caught += 1
        print(f"  {verdict:16s} {label}  (via {testname})")

    print("=" * 72)
    print(f"{caught}/{len(MUTATIONS)} mutations caught")
    if caught < len(MUTATIONS):
        print("A surviving mutation means that test cannot detect a real bug "
              "in the primitive it covers. Strengthen it before measuring.")
        return 1
    # And the suite must still be green once every mutation is reverted.
    selftest._results.clear()
    rc = selftest.main()
    print("\nsuite green after reverting all mutations: "
          f"{'yes' if rc == 0 else 'NO'}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
