"""Does a model stay in a recording where 2.1.5 leaves it, or the other way round? On the clean held-out clips, at
every pair of neighbouring half-phones inside a word where 2.1.5's two units are known: 2.1.5 continues (next unit
of the same recording) or changes recording; the model does one or the other. A model with no leaning errs equally
often both ways.
  S215_VD=VOICE python stay_bias.py RENDERS_ROOT N A,B,C DENSE FE_DIR TEXT_DIR NAME [NAME ...]
Also: when the model stays where 2.1.5 leaves, the pitch of the model's unit against 2.1.5's (stored steps), since a
stay that drifts low is what the ear reports ("Dakota", "tornado")."""
import json
import re
import sys
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np

from rank_fit import Voice
from tom_choice import VD


def main():
    root, n = Path(sys.argv[1]), int(sys.argv[2])
    a, b, c = (int(x) for x in sys.argv[3].split(","))
    dense, fe, txt = Path(sys.argv[4]), Path(sys.argv[5]), Path(sys.argv[6])
    names = sys.argv[7:]
    mid = Voice(VD).f0_start.astype(float)
    stems = sorted(p.stem for p in dense.glob("*.json") if (fe / f"{p.stem}.fe").exists())
    stems = [s for s in np.random.default_rng(1).permutation(stems).tolist()[b:c] if (txt / f"{s}.txt").exists()][:n]
    gold = {}
    for stem in stems:
        d = json.loads((dense / f"{stem}.json").read_text())
        lab = {(q["p"], q["h"]): q["unit"] for q in d["positions"] if q["unit"] >= 0 and q["conf"] >= 1.0}
        words, p0 = [], 0
        for tok in re.findall(r"<[^>]*>", (fe / f"{stem}.fe").read_text(encoding="utf-8", errors="replace")):
            ph = re.findall(r"([a-z]+)\(p", tok)
            words.append((re.sub(r"[^a-z0-9']", "", tok[1:].split()[0].lower()), ph, [lab.get((p0 + k, h), -1) for k in range(len(ph)) for h in (0, 1)]))
            p0 += len(ph)
        gold[stem] = words
    print(f"{'model':14} {'pairs':>7} | 2.1.5 continues {'':6} model too {'model leaves':>13} | 2.1.5 leaves {'':6} model too {'model STAYS':>12} | leaves per 100 pairs: 2.1.5 / model | "
          f"model stays where 2.1.5 leaves: pitch model - 2.1.5 median, 4+ lower, 4+ higher")
    for name in names:
        cc = cl = lc = ll = 0
        dp = []
        for stem in stems:
            wj = root / name / f"{stem}.words.json"
            if not wj.exists():
                continue
            table = json.loads(wj.read_text())
            gw = gold[stem]
            sm = SequenceMatcher(None, [re.sub(r"[^a-z0-9']", "", x["w"]) for x in table], [w for w, _, _ in gw], autojunk=False)
            for blk in sm.get_matching_blocks():
                for k in range(blk.size):
                    x, (_, ph, g) = table[blk.a + k], gw[blk.b + k]
                    if x["ph"] != ph:
                        continue
                    us = x["units"]
                    for h in range(1, len(us)):
                        if g[h] < 0 or g[h - 1] < 0:
                            continue
                        gc, mc = g[h] == g[h - 1] + 1, us[h] == us[h - 1] + 1
                        cc += gc and mc
                        cl += gc and not mc
                        ll += (not gc) and not mc
                        lc += (not gc) and mc
                        if (not gc) and mc and mid[us[h]] > 20 and mid[g[h]] > 20:
                            dp.append(mid[us[h]] - mid[g[h]])
        tot = cc + cl + lc + ll
        dp = np.array(dp)
        print(f"{name:14} {tot:7d} | {cc + cl:15d} {100 * cc / max(cc + cl, 1):15.1f}% {100 * cl / max(cc + cl, 1):12.1f}% | {lc + ll:12d} {100 * ll / max(lc + ll, 1):15.1f}% {100 * lc / max(lc + ll, 1):11.1f}% | "
              f"{100 * (lc + ll) / max(tot, 1):22.1f} / {100 * (cl + ll) / max(tot, 1):.1f} | {np.median(dp):+31.1f} {100 * np.mean(dp <= -4):8.1f}% {100 * np.mean(dp >= 4):8.1f}%   "
              f"(model leaves wrongly {cl}, stays wrongly {lc})")


if __name__ == "__main__":
    main()
