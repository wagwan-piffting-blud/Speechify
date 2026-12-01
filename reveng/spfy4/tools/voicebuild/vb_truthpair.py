#!/usr/bin/env python3
"""Compare two `vb_truthtest` rounds that probed the SAME instants.

Round A and round B differ in exactly one thing -- the build -- and were cut at
identical (stem, time) positions, so the listener's two answers for a position
are a matched pair and McNemar is the right test, not a comparison of two
accuracy percentages.

⚠ 'x' is not a wrong answer, it is a third outcome, and it moves: a build that
turns undecideds into correct calls has become MORE detectable even if its
accuracy on decided pairs is unchanged. Both transitions are reported.

⛔ With ~18 positions this design is underpowered by construction. The output
prints the exact p AND the count of discordant pairs, because a McNemar on
three discordant pairs cannot reach significance no matter which way they fall,
and reporting the percentage alone would hide that.

    py vb_truthpair.py --a /home/wags/ctmp/truthtest --b /home/wags/ctmp/truthtest_hold
"""
import argparse
import json
import math
import re
import sys
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

LINE = re.compile(r"^\s*(\d+)\s*=\s*([abx])\s*(?:,\s*(.*))?$", re.I)


def load(d):
    d = Path(d)
    key = {r["clip"]: r for r in
           json.loads((d / "ANSWER_KEY.json").read_text(encoding="utf-8"))}
    out = {}
    for line in (d / "LABELS.txt").read_text(encoding="utf-8",
                                             errors="replace").splitlines():
        m = LINE.match(line)
        if not m:
            continue
        clip = m.group(1).zfill(2)
        k = key.get(clip)
        if not k:
            continue
        pick = m.group(2).lower()
        truth = "a" if k["a"] == "her" else "b"
        res = "x" if pick == "x" else ("ok" if pick == truth else "no")
        out[(k["stem"], round(float(k["t_s"]), 2))] = res
    return out


def binom_two_sided(k, n, p=0.5):
    if n == 0:
        return float("nan")

    def pmf(i):
        return math.comb(n, i) * (p ** i) * ((1 - p) ** (n - i))

    obs = pmf(k)
    return min(1.0, sum(pmf(i) for i in range(n + 1)
                        if pmf(i) <= obs + 1e-12))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--a", required=True)
    ap.add_argument("--b", required=True)
    ap.add_argument("--label-a", default="A")
    ap.add_argument("--label-b", default="B")
    g = ap.parse_args()

    A, B = load(g.a), load(g.b)
    both = sorted(set(A) & set(B))
    print(f"{len(A)} / {len(B)} labelled, {len(both)} positions probed in both")
    if not both:
        return 1

    for tag, D in ((g.label_a, A), (g.label_b, B)):
        ok = sum(1 for k in both if D[k] == "ok")
        no = sum(1 for k in both if D[k] == "no")
        x = sum(1 for k in both if D[k] == "x")
        acc = 100.0 * ok / max(ok + no, 1)
        print(f"  {tag:<12} {ok} correct, {no} wrong, {x} undecided   "
              f"accuracy {acc:.1f}%   p={binom_two_sided(ok, ok + no):.4f}")

    b_only = sum(1 for k in both if A[k] == "no" and B[k] == "ok")
    a_only = sum(1 for k in both if A[k] == "ok" and B[k] == "no")
    disc = a_only + b_only
    print(f"\nMcNemar, positions DECIDED in both rounds")
    print(f"  {g.label_b} right where {g.label_a} was wrong : {b_only}")
    print(f"  {g.label_a} right where {g.label_b} was wrong : {a_only}")
    if disc:
        print(f"  discordant {disc}   exact p = "
              f"{binom_two_sided(b_only, disc):.4f}")
        if disc < 6:
            print(f"  ⛔ {disc} discordant pairs cannot reach p<0.05 whichever "
                  f"way they fall.\n     UNDERPOWERED -- this is not a null "
                  f"result, it is no result.")
    else:
        print("  no discordant pairs")

    x2ok = sum(1 for k in both if A[k] == "x" and B[k] == "ok")
    ok2x = sum(1 for k in both if A[k] == "ok" and B[k] == "x")
    x2no = sum(1 for k in both if A[k] == "x" and B[k] == "no")
    print(f"\nundecided movement: {g.label_a} 'x' -> {g.label_b} correct "
          f"{x2ok}, -> wrong {x2no}   |   {g.label_a} correct -> "
          f"{g.label_b} 'x' {ok2x}")

    print(f"\n{'stem':<32}{'t_s':>7}{g.label_a:>10}{g.label_b:>10}")
    for k in both:
        mark = "  <-" if A[k] != B[k] else ""
        print(f"{k[0]:<32}{k[1]:>7.2f}{A[k]:>10}{B[k]:>10}{mark}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
