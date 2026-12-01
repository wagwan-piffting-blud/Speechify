"""Off-air gap decoder results split by how well the gap half-phone is pinned: both sides / one side, and distance
(in half-phones) from the nearest anchor. Per group and margin: share kept on the right audio, on the wrong audio,
and the share of kept labels that is NOT chance by that comparison (1 - wrong / right).
  python gap_split.py GAP_DIR SWAP_GAP_DIR"""
import json
import sys
from pathlib import Path

import numpy as np


def load(d):
    out = []
    for p in sorted(Path(d).glob("*.json")):
        j = json.loads(p.read_text())
        edges = sorted([a[0] - 1 for a in j["anchors"]] + [a[0] + a[2] for a in j["anchors"]])
        e = np.array(edges) if edges else np.array([10 ** 9])
        for s, v in j["gap"].items():
            out.append((v[1], v[3] if len(v) > 3 else 2, int(np.min(np.abs(e - int(s)))), v[0] == v[2]))
    return np.array(out, float)


def main():
    a, b = load(sys.argv[1]), load(sys.argv[2])
    print(f"right audio {len(a)} gap half-phones, wrong audio {len(b)}")
    groups = [("pinned on both sides", lambda x: x[:, 1] == 2), ("one side, next to the anchor (0-1 away)", lambda x: (x[:, 1] == 1) & (x[:, 2] <= 1)),
              ("one side, 2-4 away", lambda x: (x[:, 1] == 1) & (x[:, 2] >= 2) & (x[:, 2] <= 4)), ("one side, 5+ away", lambda x: (x[:, 1] == 1) & (x[:, 2] >= 5)),
              ("the pick is the selector's first choice", lambda x: x[:, 3] == 1), ("the pick is another unit", lambda x: x[:, 3] == 0)]
    for name, f in groups:
        ma, mb = f(a), f(b)
        if not ma.any() or not mb.any():
            continue
        print(f"   {name}: {int(ma.sum())} half-phones ({100 * ma.mean():.1f}%)")
        for t in (1.0, 2.0, 3.0, 5.0):
            ra, rb = np.mean(a[ma, 0] >= t), np.mean(b[mb, 0] >= t)
            print(f"      margin >= {t:3.1f}: right audio keeps {100 * ra:5.2f}% ({int((a[ma, 0] >= t).sum())}), wrong audio {100 * rb:5.2f}%; not chance about {100 * max(0.0, 1 - rb / ra) if ra > 0 else 0:4.0f}%")


if __name__ == "__main__":
    main()
