"""A text the model rendered (word_pitch.py's .words.json) against the units 2.1.5 itself played in a clean clip of
the same text (dense labels): per word, both unit sequences, whether they are the same, where each one changes
recording, and the pitch of each (stored steps, middle of each voiced unit).
  S215_VD=VOICE python gold_vs_model.py WORDS.json CLIP.fe CLIP_DENSE.json [--words w1,w2] [--all] [--conf 1.0]
Without --words / --all: the words where the two differ."""
import json
import re
import sys
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np

from rank_fit import Voice
from tom_choice import VD


def arg(name, default):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def runs(u):
    out = []
    for h, x in enumerate(u):
        if h and x >= 0 and x == u[h - 1] + 1:
            out[-1][1] = x
        else:
            out.append([x, x])
    return " ".join("?" if p < 0 else (f"{p}..{q}" if q != p else str(p)) for p, q in out)


def main():
    table = json.loads(Path(sys.argv[1]).read_text())
    fe = Path(sys.argv[2]).read_text(encoding="utf-8", errors="replace")
    d = json.loads(Path(sys.argv[3]).read_text())
    th = float(arg("--conf", 1.0))
    only = [w for w in arg("--words", "").lower().split(",") if w]
    vo = Voice(VD)
    mid = vo.f0_start.astype(float)
    lab = {(q["p"], q["h"]): (q["unit"] if q["conf"] >= th else -1) for q in d["positions"]}
    gw, p0 = [], 0
    for tok in re.findall(r"<[^>]*>", fe):
        ph = re.findall(r"([a-z]+)\(p", tok)
        gw.append((re.sub(r"[^a-z0-9']", "", tok[1:].split()[0].lower()), ph, [lab.get((p0 + k, h), -1) for k in range(len(ph)) for h in (0, 1)]))
        p0 += len(ph)
    sm = SequenceMatcher(None, [re.sub(r"[^a-z0-9']", "", x["w"]) for x in table], [w for w, _, _ in gw], autojunk=False)
    n = same = known = hp = hp_same = 0
    dp = []
    for blk in sm.get_matching_blocks():
        for k in range(blk.size):
            x, (w, ph, g) = table[blk.a + k], gw[blk.b + k]
            if x["ph"] != ph:
                continue
            m = x["units"]
            n += 1
            full = all(u >= 0 for u in g)
            known += full
            same += full and g == m
            hp += sum(u >= 0 for u in g)
            hp_same += sum(u >= 0 and u == v for u, v in zip(g, m))
            gp = [mid[u] for u in g if u >= 0 and mid[u] > 20]
            mp_ = [mid[u] for u in m if u >= 0 and mid[u] > 20]
            if gp and mp_:
                dp.append(np.mean(mp_) - np.mean(gp))
            if "--all" in sys.argv or (only and w in only) or (not only and full and g != m):
                gc = sum(1 for a, b in zip(g, g[1:]) if a >= 0 and b >= 0 and b != a + 1)
                print(f"{blk.a + k:4d} {w:14s} {' '.join(ph):22s} {'SAME' if g == m else 'diff'}  pitch 2.1.5 {np.mean(gp) if gp else float('nan'):6.1f} "
                      f"model {np.mean(mp_) if mp_ else float('nan'):6.1f}   cuts 2.1.5 {gc} model {x['cuts']}{'+' if x['cut_before'] else ''}\n"
                      f"        2.1.5: {runs(g)}\n        model: {runs(m)}")
    dp = np.array(dp)
    print(f"{n} words matched; fully labelled {known}, of those the model plays the same units in {same} ({100 * same / max(known, 1):.1f}%); "
          f"labelled half-phones the same {100 * hp_same / max(hp, 1):.1f}% of {hp}")
    print(f"word pitch, model minus 2.1.5 (steps): median {np.median(dp):+.2f}, typical miss {np.median(np.abs(dp)):.2f}, "
          f"4+ steps low in {int(np.sum(dp <= -4))} words, 4+ high in {int(np.sum(dp >= 4))} of {len(dp)}")


if __name__ == "__main__":
    main()
