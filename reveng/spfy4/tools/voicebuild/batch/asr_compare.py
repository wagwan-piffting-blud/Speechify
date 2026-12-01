"""Paired comparison of the two ASR arms, per utterance.

Both arms transcribed the SAME 4,342 sentences with the same model and the same
reference, so the comparison is paired and most lines tie -- a rank test on the
differences is the right instrument, not a difference of two corpus means
([[feedback_paired_test_not_median]]).

The corpus WER is reported beside it as the effect SIZE, because a p-value
alone does not say whether the difference matters
([[feedback_null_result_is_not_safety]]).

The per-file tail is the operational output: a stem where one arm is far worse
than the other is a candidate for the build's drop list, and a stem where BOTH
are bad is a reference artefact, not a render defect.
"""
import csv
import sys
import argparse

import numpy as np


def load(p):
    out = {}
    with open(p, encoding="utf-8") as f:
        for d in csv.DictReader(f):
            try:
                out[d["stem"]] = (int(d["edits"]), int(d["n_ref"]),
                                  d["ref"], d["hyp"])
            except (ValueError, KeyError):
                pass
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--a", required=True, metavar="TAG=CSV")
    ap.add_argument("--b", required=True, metavar="TAG=CSV")
    ap.add_argument("--top", type=int, default=12)
    args = ap.parse_args()

    ta, pa = args.a.split("=", 1)
    tb, pb = args.b.split("=", 1)
    A, B = load(pa), load(pb)
    common = sorted(set(A) & set(B))
    print(f"{ta}: {len(A)}   {tb}: {len(B)}   paired: {len(common)}")

    ea = np.array([A[s][0] for s in common], float)
    eb = np.array([B[s][0] for s in common], float)
    n = np.array([A[s][1] for s in common], float)
    print(f"corpus WER   {ta} {100 * ea.sum() / n.sum():.3f}%   "
          f"{tb} {100 * eb.sum() / n.sum():.3f}%   "
          f"({tb} is {ea.sum() - eb.sum():+.0f} edits)")

    d = eb - ea
    ties = int((d == 0).sum())
    win_b = int((d < 0).sum())
    win_a = int((d > 0).sum())
    print(f"per utterance: {tb} better on {win_b}, worse on {win_a}, "
          f"tied on {ties}")

    try:
        from scipy.stats import wilcoxon
        nz = d[d != 0]
        if nz.size:
            st, p = wilcoxon(nz)
            print(f"Wilcoxon on the {nz.size} non-tied pairs: p = {p:.4g}")
    except ImportError:
        pass

    # sign test is distribution-free and needs nothing installed
    k, m = win_b, win_b + win_a
    if m:
        print(f"sign test: {tb} wins {k}/{m} = {100 * k / m:.1f}% "
              f"of decided pairs")

    print(f"\nworst for {tb} relative to {ta} "
          f"(candidate drops; both-bad = reference artefact)")
    order = np.argsort(-(d / np.maximum(n, 1)))
    for i in order[:args.top]:
        s = common[i]
        print(f"  {s:<20} {ta} {A[s][0]:>3}/{A[s][1]:<3} "
              f"{tb} {B[s][0]:>3}/{B[s][1]:<3}")
        print(f"      ref: {A[s][2][:96]}")
        print(f"      {tb}: {B[s][3][:96]}")


if __name__ == "__main__":
    main()
