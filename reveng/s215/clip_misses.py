"""Where a held-out clip's selector picks leave 2.1.5, word by word (from voice_eval.sh's picks dump).
Per word: its sounds, how many of its half-phones 2.1.5's unit is known for, how many of those the learned selector
and stock selection matched, and the recordings 2.1.5 / the selector took the word from.
  [source donna_env.sh;] S215_VD=VOICE_DIR python clip_misses.py TAG STEM"""
import json
import re
import sys
from pathlib import Path

from rank_fit import Voice
from tom_choice import FE, VD


def words(path):
    out = []
    for tok in re.findall(r"<[^>]*>", path.read_text(encoding="utf-8", errors="replace")):
        body = tok[tok.find("[") + 1:tok.rfind("]")] if "[" in tok else ""
        ph = [t[:t.index("(")] for t in body.split() if "(p" in t]
        if ph:
            out.append((tok[1:].split()[0], ph))
    return out


def main():
    tag, stem = sys.argv[1], sys.argv[2]
    d = json.loads(Path(f"/home/wags/ctmp/s2lab/s215model/{tag}/9_picks.json").read_text())[stem]
    vo = Voice(VD)
    gold, model, stock = ({int(k): v for k, v in d[n].items()} for n in ("gold", "model", "stock"))

    def recs(pk, slots):
        r = []
        for s in slots:
            u = pk.get(s, -1)
            f = int(vo.file_idx[u]) if 0 <= u < vo.n else -1
            if not r or r[-1] != f:
                r.append(f)
        return " ".join("?" if f < 0 else str(f) for f in r)

    p = 0
    print(f"{'word':14s} {'sounds':28s} known  learned  stock   2.1.5's recordings | the selector's")
    for w, ph in words(FE / f"{stem}.fe"):
        slots = range(2 * p, 2 * (p + len(ph)))
        known = [s for s in slots if gold.get(s, -1) >= 0]
        m = sum(model.get(s) == gold[s] for s in known)
        k = sum(stock.get(s) == gold[s] for s in known)
        print(f"{w:14s} {' '.join(ph):28s} {len(known):2d}/{len(slots):2d}   {m:2d}      {k:2d}     {recs(gold, slots)} | {recs(model, slots)}")
        p += len(ph)


if __name__ == "__main__":
    main()
