"""Renders of one clean clip's text against 2.1.5's own units for it: whole words played with exactly 2.1.5's units,
per render, and the words the first render gets right that another one loses (and the other way round).
  python gold_exact.py DENSE.json FE_FILE NAME=WORDS.json [NAME=WORDS.json ...]"""
import json
import re
import sys
from difflib import SequenceMatcher
from pathlib import Path


def main():
    d = json.loads(Path(sys.argv[1]).read_text())
    lab = {(q["p"], q["h"]): q["unit"] for q in d["positions"] if q["unit"] >= 0 and q["conf"] >= 1.0}
    gw, p0 = [], 0
    for tok in re.findall(r"<[^>]*>", Path(sys.argv[2]).read_text(encoding="utf-8", errors="replace")):
        ph = re.findall(r"([a-z]+)\(p", tok)
        gw.append((re.sub(r"[^a-z0-9']", "", tok[1:].split()[0].lower()), ph, [lab.get((p0 + k, h), -1) for k in range(len(ph)) for h in (0, 1)]))
        p0 += len(ph)
    res = {}
    for a in sys.argv[3:]:
        name, f = a.split("=", 1)
        table = json.loads(Path(f).read_text())
        sm = SequenceMatcher(None, [re.sub(r"[^a-z0-9']", "", x["w"]) for x in table], [w for w, _, _ in gw], autojunk=False)
        ok = {}
        for blk in sm.get_matching_blocks():
            for k in range(blk.size):
                x, (w, ph, g) = table[blk.a + k], gw[blk.b + k]
                if x["ph"] == ph and all(u >= 0 for u in g):
                    ok[blk.b + k] = x["units"] == g
        res[name] = ok
        print(f"{name:20s} {sum(ok.values())} of {len(ok)} known words exact ({100 * sum(ok.values()) / max(len(ok), 1):.1f}%)")
    names = list(res)
    for n in names[1:]:
        lost = [gw[k][0] for k in res[names[0]] if res[names[0]][k] and k in res[n] and not res[n][k]]
        won = [gw[k][0] for k in res[names[0]] if not res[names[0]][k] and res[n].get(k)]
        print(f"{n}: loses {len(lost)} words {names[0]} has right ({' '.join(lost)}); gains {len(won)} ({' '.join(won)})")


if __name__ == "__main__":
    main()
