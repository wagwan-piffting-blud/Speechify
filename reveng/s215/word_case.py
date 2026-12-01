"""One word across the held-out test clips: what 2.1.5 plays (confident half-phones), what the selector plays with no
pins, what stock 3.0.5 plays, grouped by the distinct unit sequences, with the neighbouring words.
  source tom_env.sh; python word_case.py PICKS.json WORD [--max 12]"""
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

from gold_repeats import parse_fe
from tom_choice import FE, arg


def main():
    picks = json.loads(Path(sys.argv[1]).read_text())
    word, mx = sys.argv[2].lower(), int(arg("--max", 12))
    forms = {n: Counter() for n in ("gold", "model", "stock")}
    pairs = Counter()
    ctx = defaultdict(Counter)
    pos_bad = Counter()
    n = 0
    for stem, d in picks.items():
        words, _ = parse_fe(FE / f"{stem}.fe")
        g, m, s = ({int(k): v for k, v in d[x].items()} for x in ("gold", "model", "stock"))
        for wi, (w, ph, pid, p0) in enumerate(words):
            if w != word:
                continue
            n += 1
            ss = range(2 * p0, 2 * (p0 + len(ph)))
            gs, ms, st = (tuple(x.get(q, -1) for q in ss) for x in (g, m, s))
            forms["gold"][gs] += 1
            forms["model"][ms] += 1
            forms["stock"][st] += 1
            ok = all(a < 0 or a == b for a, b in zip(gs, ms))
            pairs[(gs, ms)] += 1
            pw = words[wi - 1][0] if wi and words[wi - 1][2] == pid else "|"
            nw = words[wi + 1][0] if wi + 1 < len(words) and words[wi + 1][2] == pid else "|"
            ctx[ok][f"{pw} _ {nw}"] += 1
            for i, (a, b) in enumerate(zip(gs, ms)):
                if a >= 0 and a != b:
                    pos_bad[i] += 1
    print(f"'{word}': {n} occurrences in {len(picks)} test clips")
    for name in ("gold", "model", "stock"):
        print(f"  {name}: {len(forms[name])} distinct sequences; most common:")
        for seq, c in forms[name].most_common(mx if name != "stock" else 4):
            print(f"     {c:4}  " + " ".join(f"{u:6d}" if u >= 0 else "     ." for u in seq))
    print("  2.1.5 (first line) against the selector (second line), most common pairings:")
    for (gs, ms), c in pairs.most_common(mx):
        same = all(a < 0 or a == b for a, b in zip(gs, ms))
        print(f"     {c:4} {'same' if same else 'DIFF'}  " + " ".join(f"{u:6d}" if u >= 0 else "     ." for u in gs))
        if not same:
            print("                " + " ".join(f"{u:6d}" if a < 0 or u != a else "     =" for a, u in zip(gs, ms)))
    print("  half-phone index where the selector differs from a confident 2.1.5 unit: " + ", ".join(f"{i}: {c}" for i, c in sorted(pos_bad.items())))
    for ok in (True, False):
        print(f"  neighbours where the selector {'matches' if ok else 'differs'}: " + ", ".join(f"{k} {c}" for k, c in ctx[ok].most_common(10)))


if __name__ == "__main__":
    main()
