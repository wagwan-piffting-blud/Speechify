"""One word in one immediate context, split by WHICH units 2.1.5 plays at a given half-phone (or "unlabelled" when
the decode is not confident there): what wider context goes with each form? Prints, per form, the most common words
two and three before, and the first words of the next phrase.
  source tom_env.sh; python form_context.py WORD PREV NEXT POSITION [--top 6]"""
import json
import sys
from collections import Counter, defaultdict

from gold_repeats import parse_fe
from tom_choice import DENSE, FE, arg


def main():
    word, prev, nxt, at = sys.argv[1].lower(), sys.argv[2].lower(), sys.argv[3].lower(), int(sys.argv[4])
    top = int(arg("--top", 6))
    forms = defaultdict(lambda: defaultdict(Counter))
    count = Counter()
    for f in sorted(DENSE.glob("*.json")):
        if not (FE / f"{f.stem}.fe").exists():
            continue
        words, npn = parse_fe(FE / f"{f.stem}.fe")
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
            q = pos.get(2 * p0 + at)
            form = q["unit"] if q and q["conf"] >= 1.0 else "unlabelled"
            count[form] += 1

            def wd(k):
                j = wi + k
                if not 0 <= j < len(words):
                    return "(clip edge)"
                return words[j][0] + ("" if words[j][2] == pid else "'")
            forms[form]["2 before"][wd(-2)] += 1
            forms[form]["3 and 2 before"][wd(-3) + " " + wd(-2)] += 1
            forms[form]["next"][wd(1)] += 1
            forms[form]["next two"][wd(1) + " " + wd(2)] += 1
            forms[form]["clip"][f.stem.split("_")[-1][:6]] += 1
    print(f"'{prev} {word} {nxt}', by the unit at half-phone {at} (a word marked ' belongs to another phrase):")
    for form, c in count.most_common(top):
        print(f"\n  {form}: {c} occurrences")
        for k in ("2 before", "3 and 2 before", "next", "next two", "clip"):
            print(f"     {k:15}: " + ", ".join(f"{w} {n}" for w, n in forms[form][k].most_common(7)))


if __name__ == "__main__":
    main()
