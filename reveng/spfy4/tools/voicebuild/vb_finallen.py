#!/usr/bin/env python3
"""Does the CORPUS lengthen phrase-final phones, and does the render keep it?

`vb_durstat.py` found the render's phrase-final half-phones 16.5% SHORTER than
the reference's while its phrase-medial ones are 9.5% longer -- the reference
lengthens phrase-final by +48.9%, we manage +13.6%. A per-phone duration floor
cannot fix that, because the same phone is too long in one position and too
short in the other. But it matters a great deal WHERE the lengthening was lost:

    corpus has it, render lost it   -> target/selection, fixable in the build
    corpus never had it             -> alignment or the speaker; a floor is
                                       the wrong tool either way

This measures it straight off the aligner's own tiers: a phone is phrase-final
if the next word interval is silence (or it is the last one). Compared against
the SAME statistic computed on the reference voice's inventory, which is where
the +48.9% came from.

    py vb_finallen.py --tg /home/wags/ctmp/donnast2_tg8_arpacanon_flat
"""
import argparse
import os
import re
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

IV = re.compile(r"intervals \[\d+\]:\s*xmin = ([\d.]+)\s*xmax = ([\d.]+)\s*"
                r'text = "([^"]*)"')
TIER = re.compile(r'name = "(\w+)"')


def tiers(path):
    """{tier name: [(xmin, xmax, text), ...]} for a Praat long TextGrid."""
    txt = Path(path).read_text(encoding="utf-8", errors="replace")
    out, order = {}, []
    for m in TIER.finditer(txt):
        order.append((m.start(), m.group(1)))
    order.append((len(txt), None))
    for i in range(len(order) - 1):
        lo, name = order[i]
        hi = order[i + 1][0]
        out[name] = [(float(a), float(b), c)
                     for a, b, c in IV.findall(txt[lo:hi])]
    return out


def one(path):
    """(final, medial) lists of (phone, ms) for one recording."""
    t = tiers(path)
    words = t.get("words") or []
    phones = t.get("phones") or []
    if not words or not phones:
        return [], []
    # the end time of every word that is followed by silence
    ends = []
    for i, (_a, b, txt) in enumerate(words):
        if not txt.strip():
            continue
        nxt = words[i + 1] if i + 1 < len(words) else None
        if nxt is None or not nxt[2].strip():
            ends.append(b)
    ends = np.array(ends) if ends else np.zeros(0)
    fin, mid = [], []
    for a, b, ph in phones:
        ph = ph.strip()
        if not ph or ph in ("sil", "sp", "spn", ""):
            continue
        ms = (b - a) * 1000.0
        if ms <= 0 or ms > 1000.0:
            continue
        isfin = bool(ends.size) and bool(np.any(np.abs(ends - b) < 1e-6))
        (fin if isfin else mid).append((ph, ms))
    return fin, mid


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tg", default=r"/home/wags/ctmp/donnast2_tg8_arpacanon_flat")
    ap.add_argument("--workers", type=int, default=min(24, os.cpu_count() or 8))
    a = ap.parse_args()

    files = sorted(Path(a.tg).glob("*.TextGrid"))
    print(f"{len(files)} TextGrids in {a.tg}")
    fin, mid = [], []
    with ProcessPoolExecutor(max_workers=a.workers) as ex:
        for f, m in ex.map(one, [str(x) for x in files], chunksize=16):
            fin.extend(f)
            mid.extend(m)

    fa = np.array([m for _p, m in fin])
    ma = np.array([m for _p, m in mid])
    print(f"\nWHOLE PHONES from the aligner (not half-phones)")
    print(f"  phrase-final  n={fa.size:<7d} mean {fa.mean():>6.1f} ms  "
          f"median {np.median(fa):>6.1f}")
    print(f"  phrase-medial n={ma.size:<7d} mean {ma.mean():>6.1f} ms  "
          f"median {np.median(ma):>6.1f}")
    print(f"  ⭐ her corpus lengthens phrase-final by "
          f"{100.0*(fa.mean()/ma.mean()-1.0):+.1f}% "
          f"(median {100.0*(np.median(fa)/np.median(ma)-1.0):+.1f}%)")

    # per phone, where the effect is strongest -- and where it is absent
    pf, pm = {}, {}
    for p, m in fin:
        pf.setdefault(p, []).append(m)
    for p, m in mid:
        pm.setdefault(p, []).append(m)
    rows = []
    for p in sorted(set(pf) & set(pm)):
        if len(pf[p]) < 30 or len(pm[p]) < 100:
            continue
        f, m = float(np.mean(pf[p])), float(np.mean(pm[p]))
        rows.append((f / m, p, len(pf[p]), f, m))
    rows.sort()
    print(f"\n  per phone, final/medial ratio (>=30 final tokens), "
          f"8 weakest and 8 strongest of {len(rows)}:")
    for r, p, n, f, m in rows[:8] + [(None, None, None, None, None)] \
            + rows[-8:]:
        if p is None:
            print("    ...")
            continue
        print(f"    {p:<5s} n={n:<5d} final {f:>6.1f}  medial {m:>6.1f}  "
              f"x{r:.2f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
