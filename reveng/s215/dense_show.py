"""Labelled units of a clip (dense JSON + its front-end file) for chosen words, every occurrence: unit, confidence,
the unit's own sound, length and pitch, and where the recording changes.
  S215_VD=VOICE python dense_show.py DENSE.json FE_FILE WORD[,WORD...]"""
import json
import re
import sys
from pathlib import Path

from ccos_cmp import load
from rank_fit import Voice
from tom_choice import VD


def main():
    d = json.loads(Path(sys.argv[1]).read_text())
    want = sys.argv[3].lower().split(",")
    vo = Voice(VD)
    labels, _ = load(next(VD.glob("*.vin")))
    lab = {(q["p"], q["h"]): (q["unit"], q.get("conf", 0.0)) for q in d["positions"]}
    toks = re.findall(r"<[^>]*>", Path(sys.argv[2]).read_text(encoding="utf-8", errors="replace"))
    words, p0 = [], 0
    for tok in toks:
        ph = re.findall(r"([a-z]+)\(p", tok)
        words.append((re.sub(r"[^a-z0-9']", "", tok[1:].split()[0].lower()), ph, p0))
        p0 += len(ph)
    for k, (w, ph, q0) in enumerate(words):
        if w not in want:
            continue
        print(f"{words[k - 1][0] if k else '^'} [{w}] {words[k + 1][0] if k + 1 < len(words) else '$'}")
        prev = None
        for j in range(2 * len(ph)):
            u, c = lab.get((q0 + j // 2, j % 2), (-1, 0.0))
            if u < 0:
                print(f"      {ph[j // 2]:3s}{j % 2}    not labelled")
            else:
                print(f"      {ph[j // 2]:3s}{j % 2}  {'|' if prev is not None and u != prev + 1 else ' '} unit {u:6d} conf {c:4.1f} ({labels[int(vo.phone_center[u])]:3s}) length {int(vo.dur_like[u]):4d} pitch {int(vo.f0_start[u]):4d}")
            prev = u if u >= 0 else None


if __name__ == "__main__":
    main()
