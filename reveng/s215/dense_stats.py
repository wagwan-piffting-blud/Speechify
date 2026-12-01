"""What a folder of clip labels can teach the selector's parts: neighbouring half-phones that are BOTH labelled, split
into "stays in the recording" (next unit = unit + 1) and "leaves" (a join), and the lengths of the labelled runs.
A label set that only holds the insides of long runs shows almost no joins and no short runs.
  python dense_stats.py DENSE_DIR [MIN_CONF=1.0] [--stems-first N: only the first N clips of the shuffled clean list]"""
import json
import sys
from pathlib import Path

import numpy as np


def main():
    d = Path(sys.argv[1])
    mc = float(sys.argv[2]) if len(sys.argv) > 2 and not sys.argv[2].startswith("--") else 1.0
    files = sorted(d.glob("*.json"))
    if "--stems-first" in sys.argv:
        n = int(sys.argv[sys.argv.index("--stems-first") + 1])
        files = np.random.default_rng(1).permutation([f for f in files if not f.name.startswith("_")]).tolist()[:n]
    stay = leave = lab = tot = 0
    runs = []
    for f in files:
        if f.name.startswith("_"):
            continue
        pos = json.loads(Path(f).read_text())["positions"]
        tot += len(pos)
        prev = None
        cur = 0
        for q in pos:
            s = 2 * q["p"] + q["h"]
            ok = q["conf"] >= mc and q["conf"] < 50 and q["unit"] >= 0
            lab += ok
            if ok and prev is not None and prev[0] == s - 1 and prev[2] == q["chunk"]:
                if q["unit"] == prev[1] + 1:
                    stay += 1
                    cur += 1
                else:
                    leave += 1
                    runs.append(cur)
                    cur = 1
            else:
                if cur:
                    runs.append(cur)
                cur = 1 if ok else 0
            prev = (s, q["unit"], q["chunk"]) if ok else None
        if cur:
            runs.append(cur)
    r = np.array(runs)
    print(f"{d.name}: {len(files)} clips, {lab} labelled half-phones of {tot} ({100 * lab / max(tot, 1):.1f}%)")
    print(f"   labelled neighbours: {stay + leave}; stays {100 * stay / max(stay + leave, 1):.1f}%, joins {100 * leave / max(stay + leave, 1):.1f}%  ({leave} joins = {100 * leave / max(lab, 1):.2f} per 100 labelled half-phones)")
    print(f"   labelled runs: {len(r)}; of 1 unit {100 * np.mean(r == 1):.1f}%, 2-3 units {100 * np.mean((r >= 2) & (r <= 3)):.1f}%, 4-7 {100 * np.mean((r >= 4) & (r <= 7)):.1f}%, 8+ {100 * np.mean(r >= 8):.1f}%; "
          f"half-phones in runs of 1-3 units: {100 * r[r <= 3].sum() / max(r.sum(), 1):.1f}%")


if __name__ == "__main__":
    main()
