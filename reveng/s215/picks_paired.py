"""Two trained selectors on the same held-out clips, clip by clip (voice_eval.sh's 9_picks.json of each): share of
half-phones with 2.1.5's unit per clip, how many clips each one wins, and a sign test on that.
  python picks_paired.py A/9_picks.json B/9_picks.json"""
import json
import sys
from math import comb
from pathlib import Path

import numpy as np


def main():
    a, b = (json.loads(Path(p).read_text()) for p in sys.argv[1:3])
    key = next(k for k in next(iter(a.values())) if k not in ("gold", "stock"))
    rows = []
    for stem in sorted(set(a) & set(b)):
        g = {s: u for s, u in a[stem]["gold"].items() if u >= 0}
        if not g:
            continue
        ra = np.mean([a[stem][key].get(s) == u for s, u in g.items()])
        rb = np.mean([b[stem][key].get(s) == u for s, u in g.items()])
        rows.append((stem, len(g), ra, rb))
    if len(sys.argv) > 3:
        # FE_DIR: whole words too (a word counts when 2.1.5's unit is known for every half-phone of it)
        import re
        wr = []
        for stem in sorted(set(a) & set(b)):
            s0 = tot = oa = ob = 0
            for tok in re.findall(r"<[^>]*>", (Path(sys.argv[3]) / f"{stem}.fe").read_text(encoding="utf-8", errors="replace")):
                k = 2 * tok.count("(p")
                sl = [str(s) for s in range(s0, s0 + k)]
                s0 += k
                g = a[stem]["gold"]
                if k and all(g.get(s, -1) >= 0 for s in sl):
                    tot += 1
                    oa += all(a[stem][key].get(s) == g[s] for s in sl)
                    ob += all(b[stem][key].get(s) == g[s] for s in sl)
            if tot:
                wr.append((tot, oa / tot, ob / tot))
        wn, wa_, wb_ = (np.array([r[i] for r in wr]) for i in range(3))
        ca, cb = int((wa_ > wb_).sum()), int((wb_ > wa_).sum())
        mm = ca + cb
        pw = min(1.0, 2 * sum(comb(mm, i) for i in range(min(ca, cb) + 1)) / 2 ** mm) if mm else 1.0
        print(f"whole words ({int(wn.sum())} fully known): A {100 * (wa_ * wn).sum() / wn.sum():.2f}%  B {100 * (wb_ * wn).sum() / wn.sum():.2f}%; "
              f"B better in {cb} clips, A better in {ca}; sign test p = {pw:.3f}")
    n = np.array([r[1] for r in rows])
    ra, rb = np.array([r[2] for r in rows]), np.array([r[3] for r in rows])
    wa, wb = int((ra > rb).sum()), int((rb > ra).sum())
    m = wa + wb
    p = min(1.0, 2 * sum(comb(m, i) for i in range(min(wa, wb) + 1)) / 2 ** m) if m else 1.0
    print(f"{len(rows)} clips, picks column '{key}': A {100 * (ra * n).sum() / n.sum():.2f}%  B {100 * (rb * n).sum() / n.sum():.2f}% of half-phones with 2.1.5's unit")
    print(f"B better in {wb} clips, A better in {wa}, equal in {len(rows) - m}; sign test p = {p:.3f}; per-clip difference B - A: median {100 * np.median(rb - ra):+.2f}, mean {100 * np.mean(rb - ra):+.2f} points")


if __name__ == "__main__":
    main()
