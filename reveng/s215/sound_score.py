"""How close a selector SOUNDS to 2.1.5 on held-out clean clips, where the exact-unit score cannot tell: another
recording of the same sound at the same pitch and length counts as right here, and a unit an octave of creak lower
counts as wrong. From voice_eval.sh / v3_heldout.sh picks files (2.1.5's unit and the model's per half-phone) and the
voice's stored pitch and length per unit.
  S215_VD=VOICE python sound_score.py NAME=PICKS.json [NAME=PICKS.json ...]
Per model, over half-phones where 2.1.5's unit is known:
  exact      the same unit (the old score)
  pitch      both voiced: median |difference| in stored steps; share 4+ steps LOW / HIGH; and "dips" / "peaks": stretches
             of 3+ voiced half-phones in a row all 4+ steps low / high, per 1000 half-phones (what the ear catches)
  voicing    2.1.5 voiced but the model's unit is not, and the reverse
  length     median |log ratio| of the unit lengths; share 1.4x longer / shorter
  follows    correlation of pitch movement: each half-phone's pitch minus the clip median, model against 2.1.5; slope"""
import json
import sys
from pathlib import Path

import numpy as np

from rank_fit import Voice
from tom_choice import VD


def main():
    vo = Voice(VD)
    mid = vo.f0_start.astype(float)
    on, off = vo.f0_end.astype(float), vo.f0_mid.astype(float)
    pit = np.where(mid > 20, mid, np.where((on > 20) & (off > 20), (on + off) / 2, 0.0))
    dur = np.maximum(vo.dur_like.astype(float), 1.0)
    print(f"{'model':22} {'exact':>6} | {'pitch miss':>10} {'4+ low':>7} {'4+ high':>7} {'dips':>6} {'peaks':>6} | {'lost voice':>10} {'added':>6} | "
          f"{'length miss':>11} {'1.4x long':>9} {'short':>6} | {'follows r':>9} {'slope':>6}")
    for a in sys.argv[1:]:
        name, f = a.split("=", 1)
        d = json.loads(Path(f).read_text())
        key = next(k for k in next(iter(d.values())) if k not in ("gold", "stock"))
        n = ex = 0
        dp, lr, G, M = [], [], [], []
        lostv = addv = dips = peaks = nv = 0
        for stem, v in d.items():
            g = {int(s): u for s, u in v["gold"].items() if u >= 0}
            m = {int(s): u for s, u in v[key].items()}
            ss = sorted(s for s in g if m.get(s, -1) >= 0)
            if not ss:
                continue
            gu, mu = np.array([g[s] for s in ss]), np.array([m[s] for s in ss])
            n += len(ss)
            ex += int((gu == mu).sum())
            gp, mp = pit[gu], pit[mu]
            both = (gp > 0) & (mp > 0)
            lostv += int(((gp > 0) & (mp == 0)).sum())
            addv += int(((gp == 0) & (mp > 0)).sum())
            nv += int((gp > 0).sum())
            diff = np.where(both, mp - gp, 0.0)
            dp.append(diff[both])
            lr.append(np.log(dur[mu] / dur[gu]))
            if both.sum() > 20:
                G.append(gp[both] - np.median(gp[both]))
                M.append(mp[both] - np.median(mp[both]))
            sa = np.array(ss)
            for sign, tot in ((-1, "d"), (1, "p")):
                bad = both & (sign * diff >= 4)
                run = 0
                for k in range(len(sa)):
                    run = run + 1 if bad[k] and (run == 0 or sa[k] == sa[k - 1] + 1) else (1 if bad[k] else 0)
                    if run == 3:
                        if tot == "d":
                            dips += 1
                        else:
                            peaks += 1
        dp, lr, G, M = np.concatenate(dp), np.concatenate(lr), np.concatenate(G), np.concatenate(M)
        print(f"{name:22} {100 * ex / n:5.1f}% | {np.median(np.abs(dp)):10.2f} {100 * np.mean(dp <= -4):6.1f}% {100 * np.mean(dp >= 4):6.1f}% "
              f"{1000 * dips / n:6.2f} {1000 * peaks / n:6.2f} | {100 * lostv / max(nv, 1):9.1f}% {100 * addv / max(n - nv, 1):5.1f}% | "
              f"{np.median(np.abs(lr)):11.3f} {100 * np.mean(lr >= np.log(1.4)):8.1f}% {100 * np.mean(lr <= -np.log(1.4)):5.1f}% | "
              f"{np.corrcoef(G, M)[0, 1]:9.2f} {np.polyfit(G, M, 1)[0]:6.2f}")


if __name__ == "__main__":
    main()
