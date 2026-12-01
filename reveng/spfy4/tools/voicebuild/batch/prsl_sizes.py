#!/usr/bin/env python3
"""Preselection group SIZE distribution -- the render-time pool, before rendering.

The tracer showed melbourne's slots offering 2-3 candidates against jill's
37-74, and corpus-wide our pool median is 12 against her 39 with p10 = 1. That
was measured on two demo texts. The fix has to target the whole context space,
so the same quantity is read straight out of the VIN: a slot's pool IS its prsl
group, so the group-size distribution is the pool distribution without needing
a single render.

⚠ EXCLUDE THE WIDE FALLBACK GROUPS. Their key carries hp_bound sentinels and
they are not a triphone context anybody requests; counting them would inflate
our numbers with entries the starved slots never see.
"""
import os
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, r"/home/wags/Documents/Speechify/reveng/spfy4/tools")
sys.path.insert(0, r"/home/wags/Documents/Speechify/reveng/spfy4/tools/wayback")
sys.path.insert(0, r"/home/wags/Documents/Speechify/reveng/spfy4/tools/voicebuild")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import vb_vin as V              # noqa: E402
import vb_listen as L           # noqa: E402
import vb_prsl as P             # noqa: E402


def resolve(spec):
    d = L.VOICES.get(spec)
    if d is not None:
        return Path(d), spec
    p = Path(spec)
    return p, sorted(p.glob("*.vin"))[0].stem


def groups(spec):
    d, stem = resolve(spec)
    riff = V.Riff(V.read_encoded(d / f"{stem}.vin"))
    out = []
    for key, cands in P.decode_prsl(riff.get(b"prsl")):
        l, r = key // 10000, key % 100
        if l >= 92 or r >= 92:
            continue            # wide fallback, not a real triphone context
        out.append((key, len(cands)))
    return out


def main():
    arms = sys.argv[1:] or ["jill", "tom", r"/home/wags/ctmp/crsmara_cov518"]
    print(f"  {'arm':<20s} {'groups':>8s} {'units':>10s} {'mean':>7s} "
          f"{'med':>6s} {'p10':>5s} {'p25':>5s} "
          f"{'<=2':>7s} {'<=5':>7s} {'<=10':>7s}")
    for spec in arms:
        g = groups(spec)
        if not g:
            print(f"  {os.path.basename(spec):<20s} (no groups parsed)")
            continue
        n = np.array([x[1] for x in g], float)
        print(f"  {os.path.basename(spec)[:20]:<20s} {n.size:>8d} "
              f"{int(n.sum()):>10d} {n.mean():>7.1f} {np.median(n):>6.0f} "
              f"{np.percentile(n, 10):>5.0f} {np.percentile(n, 25):>5.0f} "
              f"{100.0*float((n <= 2).mean()):>6.1f}% "
              f"{100.0*float((n <= 5).mean()):>6.1f}% "
              f"{100.0*float((n <= 10).mean()):>6.1f}%")


if __name__ == "__main__":
    main()
