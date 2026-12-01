#!/usr/bin/env python3
"""Build the text the join whitelist is harvested from -- broad, not weather.

The pools a whitelist has to cover depend on TARGET COST, which depends on the
text, so the harvest set decides the coverage. `vb_poolcap.py` drew only from
`vb_corpus.json` (CRS weather), which is exactly why 59.9% of our splices in
general prose are hash misses against jill's 1.7%.

Three sources, because they fail differently:

    weather   the domain the voice is for, and the one it is already good at
    carrier   `vb_final_probe.txt`, six frames with the final word swapped --
              narrow as prose but it puts every word-final phone phrase-finally
    salad     lines of random lexicon words. Nonsense to read, but the pools
              are keyed on triphone context and this covers far more of that
              space per line than natural prose does, including cross-word
              contexts natural text would need thousands of lines to reach

⚠ `vb_general_probe.txt` IS DELIBERATELY EXCLUDED. It is the evaluation set;
harvesting from it would price exactly the joins it is used to score and the
measurement would be of memorisation.

    py vb_harvesttext.py --out /home/wags/ctmp/vb_harvest.txt --salad 800
"""
import argparse
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import DATA, SCRATCH   # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(SCRATCH / "vb_harvest.txt"))
    ap.add_argument("--weather", type=int, default=500)
    ap.add_argument("--carrier", type=int, default=285)
    ap.add_argument("--salad", type=int, default=800)
    ap.add_argument("--salad-words", type=int, default=9)
    ap.add_argument("--seed", type=int, default=1729)
    a = ap.parse_args()
    rnd = random.Random(a.seed)
    lines, tal = [], {}

    rows = json.loads(
        (DATA / "vb_corpus.json").read_text(encoding="utf-8"))["rows"]
    wx = [x["text"] for x in rows if 6 <= len(x["text"].split()) <= 25]
    rnd.shuffle(wx)
    lines += wx[:a.weather]
    tal["weather"] = len(wx[:a.weather])

    p = DATA / "vb_final_probe.txt"
    if p.is_file():
        car = [x.strip() for x in open(p, encoding="utf-8") if x.strip()]
        lines += car[:a.carrier]
        tal["carrier"] = len(car[:a.carrier])

    # ⚠ WORDS THE FE CAN PRONOUNCE. Taking them from the FE lexicon dump means
    # every salad line is made of words the front end already has a
    # pronunciation for, so no line is silently a letter-by-letter spell-out.
    lex = DATA / "vb_lex_fe.jsonl"
    words = []
    if lex.is_file():
        with open(lex, encoding="utf-8") as f:
            for line in f:
                try:
                    j = json.loads(line)
                except ValueError:
                    continue
                w = j.get("w", "")
                if w.isalpha() and 2 <= len(w) <= 12:
                    words.append(w)
    if words and a.salad:
        for _ in range(a.salad):
            ws = [rnd.choice(words) for _ in range(a.salad_words)]
            lines.append(" ".join(ws).capitalize() + ".")
        tal["salad"] = a.salad

    seen, uniq = set(), []
    for x in lines:
        if x not in seen:
            seen.add(x)
            uniq.append(x)
    with open(a.out, "w", encoding="utf-8") as f:
        f.write("\n".join(uniq) + "\n")
    print(f"  {'  '.join(f'{k} {v:,}' for k, v in tal.items())}")
    print(f"  {len(uniq):,} unique lines -> {a.out} "
          f"({os.path.getsize(a.out):,} B)")
    print(f"  lexicon words available: {len(words):,}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
