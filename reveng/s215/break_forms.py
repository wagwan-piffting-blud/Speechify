"""Does the KIND of phrase break after a word decide which units 2.1.5 plays for it? The front end marks every phrase
end with a boundary tone (L-L% or L-H%), with or without a "%" mark, and the next phrase opens as "{." or "{,", after
a pause of a stated length. Our selector sees none of that: only "a phrase ends here".
For one phrase-final word after one previous word: 2.1.5's unit at a chosen half-phone against the break signature.
  source tom_env.sh; python break_forms.py WORD PREV POSITION [--top 5]"""
import json
import re
import sys
from collections import Counter, defaultdict

from tom_choice import DENSE, FE, arg

TOK = re.compile(r"\{.?|\}|%|pau\([^)]*\)|<[^>]*>")


def parse(path):
    """-> [(word, phones, tone, break signature after it or None, index of its first phone)]"""
    out, p = [], 0
    toks = TOK.findall(path.read_text(encoding="utf-8", errors="replace"))
    for i, t in enumerate(toks):
        if not t.startswith("<"):
            continue
        body = t[t.find("[") + 1:t.rfind("]")] if "[" in t else ""
        ph = [x[:x.index("(")] for x in body.split() if "(p" in x and not x.startswith(".")]
        if not ph:
            continue
        tone = (re.findall(r";(\S+)", body) or [""])[0]
        sig, j = [], i + 1
        while j < len(toks) and not toks[j].startswith("<"):
            sig.append(toks[j])
            j += 1
        brk = " ".join(sig) if "}" in sig else None
        out.append((t[1:].split()[0].lower(), ph, tone, brk, p))
        p += len(ph)
    return out, p


def main():
    word, prev, at = sys.argv[1].lower(), sys.argv[2].lower(), int(sys.argv[3])
    top = int(arg("--top", 5))
    tab = defaultdict(Counter)
    tot = Counter()
    for f in sorted(DENSE.glob("*.json")):
        if not (FE / f"{f.stem}.fe").exists():
            continue
        words, npn = parse(FE / f"{f.stem}.fe")
        if not any(w[0] == word for w in words):
            continue
        d = json.loads(f.read_text())
        if d["n_phones"] != npn:
            continue
        pos = {2 * q["p"] + q["h"]: q for q in d["positions"]}
        for wi, (w, ph, tone, brk, p0) in enumerate(words):
            if w != word or brk is None or wi == 0 or words[wi - 1][0] != prev or words[wi - 1][3] is not None:
                continue
            q = pos.get(2 * p0 + at)
            form = q["unit"] if q and q["conf"] >= 1.0 else "unlabelled"
            sig = f"{tone or 'no tone':6} {re.sub(r'pau\(p\?d\) ', '', brk)}"
            tab[sig][form] += 1
            tot[form] += 1
    forms = [f for f, _ in tot.most_common(top)]
    print(f"'{prev} {word}' at a phrase end, 2.1.5's unit at half-phone {at}; rows = what the front end says about the break")
    print(f"{'tone   break':40} " + " ".join(f"{str(f):>11}" for f in forms) + f" {'other':>7}")
    for sig, c in sorted(tab.items(), key=lambda kv: -sum(kv[1].values())):
        n = sum(c.values())
        print(f"{sig:40} " + " ".join(f"{c[f]:11d}" for f in forms) + f" {n - sum(c[f] for f in forms):7d}")


if __name__ == "__main__":
    main()
