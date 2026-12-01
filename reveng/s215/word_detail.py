"""Half-phone by half-phone view of chosen words of a render (word_pitch.py's .words.json): the unit, its sound in the
voice, its own length, the length the model asked for, pitch asked / chosen, and where the recording changes.
  S215_VD=VOICE python word_detail.py WORDS.json WORD[,WORD...] [--first]
Lengths in ms (the model's length target is a log; shown converted)."""
import json
import sys
from pathlib import Path

import numpy as np

from ccos_cmp import load
from rank_fit import Voice
from tom_choice import VD


def main():
    table = json.loads(Path(sys.argv[1]).read_text())
    want = sys.argv[2].lower().split(",")
    vo = Voice(VD)
    labels, _ = load(next(VD.glob("*.vin")))
    seen = set()
    for k, x in enumerate(table):
        if x["w"] not in want or ("--first" in sys.argv and x["w"] in seen):
            continue
        seen.add(x["w"])
        prev = table[k - 1]["w"] if k else "^"
        nxt = table[k + 1]["w"] if k + 1 < len(table) else "$"
        print(f"{k:4d} {prev} [{x['w']}] {nxt}   front end: {' '.join(x['ph'])}")
        tot_a = tot_c = 0.0
        for h, (u, r) in enumerate(zip(x["units"], x["hp"])):
            la, lc = r[8], r[9]
            cut = h > 0 and u != x["units"][h - 1] + 1
            d = float(vo.dur_like[u])
            tot_c += d
            tot_a += d * np.exp(la - lc)
            print(f"      {x['ph'][h // 2]:3s}{h % 2}  {'|' if cut else ' '} unit {u:6d} ({labels[int(vo.phone_center[u])]:3s}) length {d:5.0f} asked {d * np.exp(la - lc):5.0f}   "
                  f"pitch asked {100 * 2 ** (r[2] / 12) if r[2] else 0:6.1f} chosen {100 * 2 ** (r[3] / 12) if r[3] else 0:6.1f}   voiced asked {r[6]:.2f}")
        print(f"      word length chosen {tot_c:.0f}, asked {tot_a:.0f}")


if __name__ == "__main__":
    main()
