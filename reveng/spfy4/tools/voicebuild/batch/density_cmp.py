#!/usr/bin/env python3
"""Local splice DENSITY, ours against jill, on identical text.

Five rounds of blind labelling refuted every single-seam hypothesis --
cross-recording, rhotics, short units -- and left one standing: how many joins
and how many distinct source recordings are packed into the ~10 half-phones
around the marked point (AUC 0.81, permutation p 0.010).

⚠ THAT IS A CORRELATION INSIDE ONE VOICE. The ear only ever judged OUR audio,
so "dense regions sound worse" cannot say whether our density is ABNORMAL. If
jill's local density matches ours, density is a property of the engine rather
than a defect of this build, and the lever has to be somewhere else.

`vb_whyseam` names the mechanism to look for: splice COUNT is unpriced -- four
whitelisted seams at ~1.2 each cost less than one 1000 miss -- so a voice with
many misses is pushed into assembling a word from many recordings.
"""
import os
import sys

import numpy as np

sys.path.insert(0, r"/home/wags/Documents/Speechify/reveng/spfy4/tools")
sys.path.insert(0, r"/home/wags/Documents/Speechify/reveng/spfy4/tools/wayback")
sys.path.insert(0, r"/home/wags/Documents/Speechify/reveng/spfy4/tools/voicebuild")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from vb_durstat import Voice, render        # noqa: E402
from vb_runlevel import units_of            # noqa: E402
from vb_earlabel import join_branches       # noqa: E402

TEXTS = [r"/home/wags/Documents/Speechify/examples/wisconsin_cdw.txt",
         r"/home/wags/Documents/Speechify/examples/nws_warning.txt"]
WORK = r"/home/wags/ctmp/durwork/density"
HALF = 5          # +-5 half-phones, the window the labels were scored on


def main():
    arms = sys.argv[1:] or ["jill", r"/home/wags/ctmp/crsmara_lvl18"]
    print(f"{'arm':<22s} {'pts':>6s} {'joins/win':>10s} {'recs/win':>9s} "
          f"{'MISSES/win':>11s} {'>=3 miss':>9s} {'miss share':>11s}")
    for spec in arms:
        v = Voice(spec)
        fi = units_of(spec)
        jn, rn, mn, secs, njoin = [], [], [], 0.0, 0
        for t in TEXTS:
            from pathlib import Path
            p = Path(t)
            res = render(v, p.read_text(encoding="utf-8", errors="replace"),
                         WORK, f"{v.label}_{p.stem}")
            br = join_branches(v, p.read_text(encoding="utf-8",
                                              errors="replace"))
            uu = [u for u in res["units"] if u["phone"] != "pau"]
            secs += sum(u["ms"] for u in uu) / 1000.0
            njoin += sum(1 for k in range(1, len(uu))
                         if uu[k]["uid"] != uu[k - 1]["uid"] + 1)
            for i in range(1, len(uu)):
                lo, hi = max(i - HALF, 0), min(i + HALF, len(uu))
                w = uu[lo:hi]
                jn.append(sum(1 for k in range(1, len(w))
                              if w[k]["uid"] != w[k - 1]["uid"] + 1))
                rn.append(len({int(fi[u["uid"]]) for u in w
                               if u["uid"] < len(fi)}))
                mn.append(sum(1 for k in range(max(i - HALF, 1),
                                               min(i + HALF, len(uu)))
                              if br.get((uu[k - 1]["uid"], uu[k]["uid"]),
                                        "same_rec").startswith("miss")))
        j, r, m = (np.array(jn, float), np.array(rn, float),
                   np.array(mn, float))
        share = m.sum() / max(j.sum(), 1e-9)
        print(f"{v.label[:22]:<22s} {j.size:>6d} {j.mean():>10.2f} "
              f"{r.mean():>9.2f} {m.mean():>11.2f} "
              f"{100.0*float((m >= 3).mean()):>8.1f}% "
              f"{100.0*share:>10.1f}%")


if __name__ == "__main__":
    main()
