"""Run labeller, the outcome (run_label2.py rows for the right audio and for the wrong audio).
For a bar on z, each clip's runs at or above it are thinned to a non-overlapping set (the set with the most
half-phones-times-margin wins). The bar is raised until the wrong-audio clips keep at most 1% of their half-phones.
Then for the right audio: how many half-phones get a label, how many of the labels are the unit the selector had
predicted, and how many are NOT (places where the audio chose something else: corrections, or errors).
  python run_label_score.py RIGHT_DIR SWAP_DIR PICKS.json [--only list|selector]"""
import json
import sys
from pathlib import Path

import numpy as np


def load(d, only):
    out = {}
    for p in sorted(Path(d).glob("*.json")):
        rows = json.loads(p.read_text())
        out[p.stem] = [r for r in rows if only is None or r["src"] in (only, "both")]
    return out


def choose(rows, bar):
    """non-overlapping runs with z >= bar maximising sum of n * (z - bar)"""
    rs = sorted((r for r in rows if r["z"] >= bar), key=lambda r: r["slot0"] + r["n"])
    if not rs:
        return []
    ends = [r["slot0"] + r["n"] for r in rs]
    best = [0.0] * (len(rs) + 1)
    take = [False] * len(rs)
    prev = [0] * len(rs)
    for i, r in enumerate(rs):
        j = int(np.searchsorted(ends, r["slot0"], side="right"))
        prev[i] = j
        w = r["n"] * (r["z"] - bar + 0.01)
        if best[j] + w > best[i]:
            best[i + 1], take[i] = best[j] + w, True
        else:
            best[i + 1] = best[i]
    out, i = [], len(rs) - 1
    while i >= 0:
        if take[i]:
            out.append(rs[i])
            i = prev[i] - 1
        else:
            i -= 1
    return out


def main():
    only = sys.argv[sys.argv.index("--only") + 1] if "--only" in sys.argv else None
    right, swap = load(sys.argv[1], only), load(sys.argv[2], only)
    picks = json.loads(Path(sys.argv[3]).read_text())
    n_right = sum(len(picks[s]) for s in right)
    n_swap = sum(len(picks[s]) for s in swap)
    bar = None
    for b in np.arange(2.0, 12.01, 0.25):
        lab = sum(r["n"] for s in swap for r in choose(swap[s], b))
        if lab <= 0.01 * n_swap:
            bar = float(b)
            break
    print(f"{'all proposals' if only is None else 'proposals from the ' + only + ' only'}: {len(right)} clips right audio ({n_right} half-phones), "
          f"{len(swap)} clips wrong audio ({n_swap})")
    if bar is None:
        print("   no bar up to 12 keeps the wrong audio at 1%")
        return
    lab = same = diff = from_list = 0
    lens = []
    for s in right:
        pk = {int(k): v[0] for k, v in picks[s].items()}
        for r in choose(right[s], bar):
            lens.append(r["n"])
            for j in range(r["n"]):
                lab += 1
                p = pk.get(r["slot0"] + j)
                same += p == r["unit0"] + j
                diff += p is not None and p != r["unit0"] + j
            from_list += r["n"] if r["src"] == "list" else 0
    print(f"   bar z >= {bar:.2f} (wrong audio keeps {100 * sum(r['n'] for s in swap for r in choose(swap[s], bar)) / n_swap:.2f}% of its half-phones)")
    print(f"   right audio: {lab} half-phones labelled = {100 * lab / n_right:.1f}%, in {len(lens)} runs (median {int(np.median(lens)) if lens else 0} units); "
          f"same unit as the selector predicted {100 * same / max(lab, 1):.1f}%, a different unit {100 * diff / max(lab, 1):.1f}%; "
          f"labelled by runs only the list proposed: {100 * from_list / max(lab, 1):.1f}%")


if __name__ == "__main__":
    main()
