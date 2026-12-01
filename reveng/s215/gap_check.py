"""What the gap decoder (gap_decode.py) adds, by margin: how many gap half-phones it would label, and - with an answer
key (clean clips) - how often they are right, split into "same unit as the selector's first choice" and "another
unit" (the informative ones), and how many of the selector's WRONG half-phones it puts right.
  python gap_check.py GAP_DIR [KEY_DENSE_DIR] [--swap SWAP_GAP_DIR]"""
import json
import sys
from pathlib import Path

import numpy as np


def load(d):
    rows, n_all, n_anchor = [], 0, 0
    for p in sorted(Path(d).glob("*.json")):
        j = json.loads(p.read_text())
        n_all += j["n_slots"]
        n_anchor += sum(a[2] for a in j["anchors"])
        rows += [(p.stem, int(s), v[0], v[1], v[2], v[3] if len(v) > 3 else 2) for s, v in j["gap"].items()]
    return rows, n_all, n_anchor


def main():
    rows, n_all, n_anchor = load(sys.argv[1])
    kd = Path(sys.argv[2]) if len(sys.argv) > 2 and not sys.argv[2].startswith("--") else None
    sw = load(sys.argv[sys.argv.index("--swap") + 1])[0] if "--swap" in sys.argv else None
    m = np.array([r[3] for r in rows])
    same = np.array([r[2] == r[4] for r in rows])
    both = np.array([r[5] == 2 for r in rows])
    print(f"{len({r[0] for r in rows})} clips, {n_all} half-phones: {n_anchor} in confirmed runs ({100 * n_anchor / n_all:.1f}%), {len(rows)} more decoded in gaps "
          f"({100 * len(rows) / n_all:.1f}%; {100 * both.mean():.0f}% of them pinned on both sides); the pick is the selector's first choice {100 * same.mean():.1f}%")
    ok = None
    if kd:
        gold = {}
        ok = np.full(len(rows), -1)
        sel_ok = np.full(len(rows), -1)
        for i, (stem, s, u, _, pk, _) in enumerate(rows):
            if stem not in gold:
                f = kd / f"{stem}.json"
                gold[stem] = {2 * q["p"] + q["h"]: q["unit"] for q in json.loads(f.read_text())["positions"] if q["conf"] >= 1.0} if f.exists() else {}
            if s in gold[stem]:
                ok[i] = gold[stem][s] == u
                sel_ok[i] = gold[stem][s] == pk
        have = ok >= 0
        print(f"   the key knows {int(have.sum())} of the gap half-phones; there the selector's first choice is right {100 * np.mean(sel_ok[have]):.1f}%, the gap decoder's pick {100 * np.mean(ok[have]):.1f}%")
    sm = np.array([r[3] for r in sw]) if sw else None
    for t in (0.0, 0.5, 1.0, 1.5, 2.0, 3.0, 5.0):
        a = m >= t
        txt = f"   margin >= {t:3.1f}: {int(a.sum()):7d} labels = {100 * a.sum() / n_all:5.2f}% of all half-phones; differ from the selector {100 * np.mean(~same[a]) if a.any() else 0:5.1f}%"
        if sm is not None:
            txt += f"; WRONG audio keeps {100 * np.mean(sm >= t):5.2f}% of its gap half-phones (right audio {100 * a.mean():5.2f}%)"
        if ok is not None:
            h = a & (ok >= 0)
            d = h & ~same
            w = (ok >= 0) & (sel_ok == 0)
            txt += (f"; key: right {100 * ok[h].mean() if h.any() else 0:5.1f}% of {int(h.sum())}; where it differs from the selector right {100 * ok[d].mean() if d.any() else 0:5.1f}% of {int(d.sum())}; "
                    f"selector's wrong ones put right {100 * np.mean(ok[w & a] == 1) * np.mean(a[w]) if w.any() and (w & a).any() else 0:5.1f}% of {int(w.sum())}")
        print(txt)


if __name__ == "__main__":
    main()
