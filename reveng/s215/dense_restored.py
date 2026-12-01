"""The clip labels (dense/tom_v1) in a built voice's unit numbering, with the restored units filled in.
Every unit goes through uid_map.npy. Where a clip plays the unit before a restored gap, then exactly the gap's
number of slots, then the unit after it (both confident), those slots get the gap's new units, marked
"restored": true with the lower of the two ends' confidence.
  python dense_restored.py VOICE_DIR OUT_DIR"""
import json
import sys
from collections import Counter
from pathlib import Path

import numpy as np

from tom_choice import DENSE


def main():
    vd, out = Path(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    um = np.load(vd / "uid_map.npy")
    build = json.loads((vd / "build.json").read_text())
    gap = {g["after_old_uid"]: g for g in build["gaps"]}
    plays, was_conf, was_right = Counter(), [], 0
    n_pos = n_conf0 = n_conf1 = 0
    for f in sorted(DENSE.glob("*.json")):
        d = json.loads(f.read_text())
        by = {2 * q["p"] + q["h"]: q for q in d["positions"]}
        fills = []
        for s, q in by.items():
            g = gap.get(q["unit"])
            if g is None or q["conf"] < 1:
                continue
            z = by.get(s + g["k"] + 1)
            if z is None or z["conf"] < 1 or z["unit"] != q["unit"] + 1:
                continue
            fills.append((s, g, min(q["conf"], z["conf"])))
        n_pos += len(by)
        n_conf0 += sum(q["conf"] >= 1 for q in by.values())
        for q in by.values():
            q["unit"] = int(um[q["unit"]])
        for s, g, c in fills:
            plays[g["rec"], g["after_old_uid"]] += 1
            for i, nu in enumerate(g["new_uids"]):
                q = by.get(s + 1 + i)
                if q is None:
                    continue
                was_conf.append(q["conf"])
                q.update(unit=nu, conf=c, contig=True, restored=True)
        n_conf1 += sum(q["conf"] >= 1 for q in by.values())
        (out / f.name).write_text(json.dumps(d))
    print(f"{len(plays)} of {len(gap)} gaps are played in the clips, {sum(plays.values())} plays, {len(was_conf)} slots newly labelled")
    print(f"   those slots before: confident on {100 * np.mean(np.array(was_conf) >= 1):.1f}% (wrongly, the unit did not exist), median confidence {np.median(was_conf):.2f}")
    print(f"confident slots: {n_conf0} -> {n_conf1} of {n_pos} ({100 * n_conf0 / n_pos:.2f}% -> {100 * n_conf1 / n_pos:.2f}%)")
    for (rec, u), c in sorted(plays.items(), key=lambda x: -x[1])[:8]:
        print(f"   {rec:15} after old unit {u}: {c} plays")
    (out.parent / f"{out.name}_plays.txt").write_text(json.dumps([{"rec": r, "after_old_uid": u, "plays": c} for (r, u), c in plays.items()]))


if __name__ == "__main__":
    main()
