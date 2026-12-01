"""Per clip, how much the run labeller labelled (labels_final.py output). A clip of another speaker confirms almost
nothing against this voice's units, so the list doubles as the speaker check.
  python labels_clips.py LABELS_DIR"""
import json
import sys
from pathlib import Path

import numpy as np


def main():
    rows = []
    for p in sorted(Path(sys.argv[1]).glob("*.json")):
        d = json.loads(p.read_text())
        k = list(d["kind"].values())
        rows.append((p.stem, d["n_slots"], sum(v == "confirmed" for v in k), sum(v == "corrected" for v in k)))
    for stem, n, a, b in sorted(rows, key=lambda r: (r[2] + r[3]) / max(r[1], 1)):
        print(f"{stem:44s} {n:5d} half-phones  confirmed {100 * a / max(n, 1):5.1f}%  corrected {100 * b / max(n, 1):4.1f}%")
    sh = np.array([(a + b) / max(n, 1) for _, n, a, b in rows])
    n = np.array([r[1] for r in rows])
    lab = np.array([r[2] + r[3] for r in rows])
    print(f"\n{len(rows)} clips, {n.sum()} half-phones: labelled {lab.sum()} = {100 * lab.sum() / max(n.sum(), 1):.1f}% "
          f"(confirmed {100 * sum(r[2] for r in rows) / max(n.sum(), 1):.1f}%, corrected {100 * sum(r[3] for r in rows) / max(n.sum(), 1):.2f}%)")
    print("clips by labelled share:  " + "  ".join(f"{lo}-{hi}%: {int(((sh >= lo / 100) & (sh < hi / 100 + (hi == 100))).sum())}" for lo, hi in ((0, 5), (5, 15), (15, 30), (30, 50), (50, 100))))
    good = sh >= 0.05
    print(f"leaving out the clips under 5% (likely another speaker or unusable audio): {int(good.sum())} clips, labelled {100 * lab[good].sum() / max(n[good].sum(), 1):.1f}%")


if __name__ == "__main__":
    main()
