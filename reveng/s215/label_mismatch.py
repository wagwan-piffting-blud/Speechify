"""How far do a corpus's segment labels sit from what the Speechify front end says for the same recording?
Per recording: FE phones (<stem>.fe, pauses dropped) against the TextGrid "phones" tier (the labels the builder
cut units by), aligned with difflib. A voice whose labels were made from the FE's own pronunciations is ~0%.
  python label_mismatch.py CORPUS_DIR TG_DIR"""
import difflib
import re
import sys
from collections import Counter
from pathlib import Path

corpus, tgd = Path(sys.argv[1]), Path(sys.argv[2])
RX = r'xmin = ([\d.]+)\s*\n?\s*xmax = ([\d.]+)\s*\n?\s*text = "(.*?)"'
n_fe = n_tg = same = 0
sub, ins, dele = Counter(), Counter(), Counter()
exact_recs = n_recs = 0
ctx_same = ctx_tot = 0
for fe in sorted(corpus.glob("*.fe")):
    tg = tgd / f"{fe.stem}.TextGrid"
    if not tg.exists():
        continue
    raw = fe.read_text(encoding="utf-8", errors="replace").split("\n")[0]
    a = [p for w in re.findall(r"<[^>]*?\[(.*?)\] >", raw) for p in re.findall(r"([a-z]+)\(p", w)]
    t = tg.read_text(encoding="utf-8", errors="replace").split('name = "phones"')[1]
    b = []
    for _, _, s in re.findall(RX, t):
        s = s.strip().lower()
        if s:
            b.append("ax" if s == "ah0" else re.sub(r"\d", "", s))
    n_recs += 1
    exact_recs += a == b
    n_fe += len(a)
    n_tg += len(b)
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    ok = [False] * len(b)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            same += i2 - i1
            for j in range(j1, j2):
                ok[j] = True
        elif tag == "replace" and i2 - i1 == j2 - j1:
            for x, y in zip(a[i1:i2], b[j1:j2]):
                sub[(x, y)] += 1
        else:
            for x in a[i1:i2]:
                dele[x] += 1
            for y in b[j1:j2]:
                ins[y] += 1
    for j in range(len(b)):
        ctx_tot += 1
        ctx_same += ok[j] and (j == 0 or ok[j - 1]) and (j + 1 == len(b) or ok[j + 1])
print(f"{n_recs} recordings; identical phone strings in {exact_recs / n_recs:.1%}")
print(f"FE phones {n_fe}, label phones {n_tg}; labels that agree with the FE {same / n_tg:.1%}; a labelled phone whose "
      f"own label AND both neighbours agree {ctx_same / ctx_tot:.1%}")
print("FE says -> label says:", ", ".join(f"{x}->{y} {c}" for (x, y), c in sub.most_common(30)))
print("in the FE only:", ", ".join(f"{x} {c}" for x, c in dele.most_common(15)))
print("in the labels only:", ", ".join(f"{x} {c}" for x, c in ins.most_common(15)))
