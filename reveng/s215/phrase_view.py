"""One phrase of one test clip, word by word: 2.1.5's units (. = not confident), the selector's, stock 3.0.5's,
with the decode's confidence, so a phrase the selector gets wrong can be read half-phone by half-phone.
  source tom_env.sh; python phrase_view.py PICKS.json STEM "first words of the phrase ..." [N_WORDS]"""
import json
import sys
from pathlib import Path

from break_forms import parse
from tom_choice import DENSE, FE


def main():
    picks = json.loads(Path(sys.argv[1]).read_text())
    stem, phrase = sys.argv[2], sys.argv[3].lower().split()
    words, _ = parse(FE / f"{stem}.fe")
    names = [w[0] for w in words]
    hits = [i for i in range(len(names)) if names[i:i + len(phrase)] == phrase]
    if not hits:
        print("phrase not found; words of the clip:", " ".join(names[:80]))
        return
    n_words = int(sys.argv[4]) if len(sys.argv) > 4 else len(phrase)
    d = picks[stem]
    gold, model, stock = ({int(k): v for k, v in d[x].items()} for x in ("gold", "model", "stock"))
    dn = json.loads((DENSE / f"{stem}.json").read_text())
    pos = {2 * q["p"] + q["h"]: q for q in dn["positions"]}
    tot = ok_m = ok_s = 0
    for w, ph, tone, brk, p0 in words[hits[0]:hits[0] + n_words]:
        ss = list(range(2 * p0, 2 * (p0 + len(ph))))
        g = [gold.get(s, -1) for s in ss]
        m = [model.get(s, -1) for s in ss]
        k = [stock.get(s, -1) for s in ss]
        tot += sum(x >= 0 for x in g)
        ok_m += sum(x >= 0 and x == y for x, y in zip(g, m))
        ok_s += sum(x >= 0 and x == y for x, y in zip(g, k))
        print(f"{w:12} {' '.join(ph)}" + (f"   [break after: {tone} {brk}]" if brk else ""))
        print("   2.1.5    " + " ".join(f"{x:6d}" if x >= 0 else "     ." for x in g))
        print("   decode   " + " ".join(f"{pos[s]['unit']:6d}" if s in pos else "     -" for s in ss) + "   (every pick, sure or not)")
        print("   conf     " + " ".join(f"{min(pos[s]['conf'], 9.99):6.2f}" if s in pos else "     -" for s in ss))
        print("   selector " + " ".join(f"{y:6d}" if x < 0 or x != y else "     =" for x, y in zip(g, m)))
        print("   stock    " + " ".join(f"{y:6d}" if x < 0 or x != y else "     =" for x, y in zip(g, k)))
    print(f"confident 2.1.5 half-phones in the phrase: {tot}; selector same {ok_m}, stock same {ok_s}")


if __name__ == "__main__":
    main()
