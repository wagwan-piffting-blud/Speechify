"""Do the clean held-out clips stay out of everything a model trained on? Same shuffled list as tom_chain.py /
target_probe.py (seed 1 over the sorted labelled clips that have a front-end file).
  python split_leak_check.py DENSE FE_DIR A,B,C [--alts DENSE_ALTS] [--extra EXTRA_DENSE ...]
     A,B,C = S215_SPLIT (train [0,A), dev [A,B), test [B,C))
Prints: per set, how many clips / labelled half-phones differ between DENSE and DENSE_ALTS (labels refilled from a
clip's own audio change the test's answer key when that clip is a test clip); and whether any EXTRA clip is one of the
clean clips."""
import json
import sys
from pathlib import Path

import numpy as np


def labels(p):
    d = json.loads(p.read_text())
    return {(q["p"], q["h"]): q["unit"] for q in d["positions"] if q["unit"] >= 0 and q["conf"] >= 1.0}, bool(d.get("alts_decoded"))


def main():
    dense, fe = Path(sys.argv[1]), Path(sys.argv[2])
    a, b, c = (int(x) for x in sys.argv[3].split(","))
    stems = sorted(p.stem for p in dense.glob("*.json") if (fe / f"{p.stem}.fe").exists())
    stems = np.random.default_rng(1).permutation(stems).tolist()
    sets = {"train": stems[:a], "dev": stems[a:b], "test": stems[b:c]}
    print(f"{len(stems)} clean clips: train {len(sets['train'])}, dev {len(sets['dev'])}, test {len(sets['test'])}")
    if "--alts" in sys.argv:
        alt = Path(sys.argv[sys.argv.index("--alts") + 1])
        for name, ss in sets.items():
            clips = added = changed = n0 = redone = 0
            for s in ss:
                l0, _ = labels(dense / f"{s}.json")
                l1, ad = labels(alt / f"{s}.json")
                redone += ad
                new = sum(k not in l0 for k in l1)
                diff = sum(k in l0 and l0[k] != u for k, u in l1.items()) + sum(k not in l1 for k in l0)
                n0 += len(l0)
                added += new
                changed += diff
                clips += bool(new or diff)
            print(f"   {name:5}: {redone} clips re-decoded, {clips} with a different key; {added} labels added, {changed} changed or dropped, of {n0}")
    clean = set(stems)
    for k, v in enumerate(sys.argv):
        if v == "--extra":
            ex = {p.stem for p in Path(sys.argv[k + 1]).glob("*.json")}
            print(f"   extra {sys.argv[k + 1]}: {len(ex)} clips, {len(ex & clean)} are clean clips ({len(ex & set(sets['test']))} test, {len(ex & set(sets['dev']))} dev)")


if __name__ == "__main__":
    main()
