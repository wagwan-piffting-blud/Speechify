"""One word in one context, across every archive recording that has it: what does each reader say 2.1.5 played?
For every clip whose front-end words contain PREV WORD (e.g. "warning for"), per half-phone of WORD:
   the selector's first choice, whether it sits in a confirmed run, the frame tracker's gap pick (gap_decode.py)
   and, when given, the matcher's gap pick (gap_match.py)
then a tally per half-phone over all recordings. Wrong reads scatter over hundreds of units; if 2.1.5 plays the same
unit in this context, it shows as a clear most-common pick, even when single reads are unreliable.
  python phrase_tally.py OUT_DIR FE_DIR PREV WORD [--matcher GM_DIR]      OUT_DIR: picks.json, gap/"""
import json
import sys
from collections import Counter
from pathlib import Path

from break_forms import parse


def main():
    out, fe_dir, prev, word = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3].lower(), sys.argv[4].lower()
    gm = Path(sys.argv[sys.argv.index("--matcher") + 1]) if "--matcher" in sys.argv else None
    picks = json.loads((out / "picks.json").read_text())
    n_inst = 0
    sel, conf, trk, mat, nxt = {}, {}, {}, {}, Counter()
    for f in sorted((out / "gap").glob("*.json")):
        stem = f.stem
        if stem not in picks or not (fe_dir / f"{stem}.fe").exists():
            continue
        words, _ = parse(fe_dir / f"{stem}.fe")
        g = json.loads(f.read_text())
        anchor = {s0 + j: u0 + j for s0, u0, n in g["anchors"] for j in range(n)}
        m = json.loads((gm / f"{stem}.json").read_text())["gap"] if gm is not None and (gm / f"{stem}.json").exists() else {}
        for i in range(1, len(words)):
            if words[i][0].lower() != word or words[i - 1][0].lower() != prev:
                continue
            n_inst += 1
            nxt[words[i + 1][0].lower() if i + 1 < len(words) else "(end)"] += 1
            p0, ph = words[i][4], words[i][1]
            for k in range(2 * len(ph)):
                s = 2 * p0 + k
                key = (k, ph[k // 2])
                sel.setdefault(key, Counter())[picks[stem].get(str(s), [-1])[0]] += 1
                if s in anchor:
                    conf.setdefault(key, Counter())[anchor[s]] += 1
                if str(s) in g["gap"] and g["gap"][str(s)][1] >= 1.0:
                    trk.setdefault(key, Counter())[g["gap"][str(s)][0]] += 1
                if str(s) in m:
                    mat.setdefault(key, Counter())[m[str(s)][0]] += 1
    print(f"'{prev} {word}': {n_inst} instances; next word most often: " + ", ".join(f"{w} x{c}" for w, c in nxt.most_common(6)))

    def show(name, tab, key):
        c = tab.get(key)
        if not c:
            print(f"      {name:34s} none")
            return
        tot = sum(c.values())
        print(f"      {name:34s} {tot:4d} reads, {len(c):4d} different units; most common: " + ", ".join(f"{u} x{k_}" for u, k_ in c.most_common(4)))

    for key in sorted(sel):
        print(f"   half-phone {key[0]} ({key[1]}):")
        show("selector's first choice", sel, key)
        show("in a confirmed run", conf, key)
        show("tracker's gap pick (margin >= 1)", trk, key)
        if gm is not None:
            show("matcher's gap pick", mat, key)


if __name__ == "__main__":
    main()
