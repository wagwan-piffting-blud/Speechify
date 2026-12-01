"""Every half-phone of one word as the dense decode left it, confident or not: unit and confidence per position, for
each occurrence in a context (previous word, next word or | for a phrase edge), so the never-confident positions can
be read directly.
  source tom_env.sh; python word_raw.py WORD PREV NEXT [--max 12] [--dense DIR --fe DIR]"""
import json
import sys
from collections import Counter
from pathlib import Path

from gold_repeats import parse_fe
from tom_choice import DENSE, FE, arg


def main():
    word, prev, nxt = (a.lower() for a in sys.argv[1:4])
    mx = int(arg("--max", 12))
    dd, fd = Path(arg("--dense", str(DENSE))), Path(arg("--fe", str(FE)))
    shown = 0
    per_pos = None
    n = 0
    for f in sorted(dd.glob("*.json")):
        if not (fd / f"{f.stem}.fe").exists():
            continue
        words, npn = parse_fe(fd / f"{f.stem}.fe")
        if not any(w[0] == word for w in words):
            continue
        d = json.loads(f.read_text())
        if d["n_phones"] != npn:
            continue
        pos = {2 * q["p"] + q["h"]: q for q in d["positions"]}
        for wi, (w, ph, pid, p0) in enumerate(words):
            if w != word:
                continue
            pw = words[wi - 1][0] if wi and words[wi - 1][2] == pid else "|"
            nw = words[wi + 1][0] if wi + 1 < len(words) and words[wi + 1][2] == pid else "|"
            if (prev != "*" and pw != prev) or (nxt != "*" and nw != nxt):
                continue
            qs = [pos.get(s) for s in range(2 * p0, 2 * (p0 + len(ph)))]
            if per_pos is None:
                per_pos = [Counter() for _ in qs]
                print(f"'{pw} {word} {nw}'  sounds: " + " ".join(ph))
            if len(qs) != len(per_pos):
                continue
            n += 1
            for i, q in enumerate(qs):
                if q:
                    per_pos[i][(q["unit"], q["conf"] >= 1.0)] += 1
            if shown < mx:
                shown += 1
                print(f"  {f.stem[:30]:30} " + " ".join(f"{q['unit']:6d}{'*' if q['conf'] >= 1 else ' '}" if q else "      - " for q in qs))
                print(f"  {'confidence':30} " + " ".join(f"{min(q['conf'], 9.99):6.2f} " if q else "      - " for q in qs))
    if per_pos is None:
        print("no occurrence")
        return
    print(f"{n} occurrences. Per half-phone: the unit picked most often (confident or not), how often, and how often any pick there is confident:")
    for i, c in enumerate(per_pos):
        tot = sum(c.values())
        units = Counter()
        for (u, _), k in c.items():
            units[u] += k
        u, k = units.most_common(1)[0] if units else (-1, 0)
        conf = sum(k2 for (_, ok), k2 in c.items() if ok)
        print(f"   {i:2d}: unit {u:6d} in {100 * k / max(tot, 1):3.0f}% of {tot}; {len(units):3d} different units; confident {100 * conf / max(tot, 1):3.0f}%")


if __name__ == "__main__":
    main()
