"""What do label sets say a word is played with? Over every clip of each DENSE dir (+ its front-end dir), for one word
(optionally only before a given next word): per half-phone, the labelled units by count with their mean confidence.
  python word_tally.py WORD[+NEXT] DENSE_DIR=FE_DIR [DENSE_DIR=FE_DIR ...] [--top 4] [--min-conf 0]"""
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path


def arg(name, default):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def main():
    word, _, nxt = sys.argv[1].lower().partition("+")
    top, min_conf = int(arg("--top", 4)), float(arg("--min-conf", 0))
    for a in sys.argv[2:]:
        if "=" not in a:
            continue
        dense, fe = (Path(x) for x in a.split("=", 1))
        cnt, conf, n, phs = defaultdict(Counter), defaultdict(float), 0, None
        for f in sorted(dense.glob("*.json")):
            ff = fe / f"{f.stem}.fe"
            if not ff.exists():
                continue
            toks = re.findall(r"<[^>]*>", ff.read_text(encoding="utf-8", errors="replace"))
            names = [re.sub(r"[^a-z0-9']", "", t[1:].split()[0].lower()) for t in toks]
            if word not in names:
                continue
            lab = None
            p0 = 0
            for k, t in enumerate(toks):
                ph = re.findall(r"([a-z]+)\(p", t)
                if names[k] == word and (not nxt or (k + 1 < len(names) and names[k + 1] == nxt)):
                    if lab is None:
                        lab = {(q["p"], q["h"]): (q["unit"], q.get("conf", 0.0)) for q in json.loads(f.read_text())["positions"]}
                    n += 1
                    phs = phs or ph
                    if ph == phs:
                        for j in range(2 * len(ph)):
                            u, c = lab.get((p0 + j // 2, j % 2), (-1, 0.0))
                            if u >= 0 and c >= min_conf:
                                cnt[j][u] += 1
                                conf[j, u] += c
                p0 += len(ph)
        print(f"== {dense}: {n} occurrences of {sys.argv[1]}")
        for j in range(2 * len(phs or [])):
            tot = sum(cnt[j].values())
            print(f"   {phs[j // 2]:3s}{j % 2} labelled {tot:5d}: " + ", ".join(f"{u} x{k} (conf {conf[j, u] / k:.1f})" for u, k in cnt[j].most_common(top)))


if __name__ == "__main__":
    main()
