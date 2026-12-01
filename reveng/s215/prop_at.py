"""What the learned targets ask for through one phrase: predicted pitch (start / middle / end) and length for every
half-phone, next to the same properties of 2.1.5's unit (where known), the selector's unit and stock's. Pitch is in
the voice's own stored units (about 0.8 semitone per step, 116 ~ 104 Hz, 126 ~ 163 Hz).
  source tom_env.sh; python prop_at.py PICKS.json STEM "words of the phrase" PROPS_DIR"""
import json
import sys
from pathlib import Path

import lightgbm as lgb
import numpy as np

import fe_breaks as FB
from break_forms import parse
from ccos_cmp import load
from rank_fit import Voice
from tom_choice import DENSE, FE, VD
from tom_decode import fe_struct

TG = Path("/home/wags/ctmp/s2lab/tgt/tom")


def main():
    picks = json.loads(Path(sys.argv[1]).read_text())
    stem, phrase, pdir = sys.argv[2], sys.argv[3].lower().split(), Path(sys.argv[4])
    vo = Voice(VD)
    labels, _ = load(next(VD.glob("*.vin")))
    id_of = {nm: i for i, nm in enumerate(labels) if nm}
    words, _ = parse(FE / f"{stem}.fe")
    names = [w[0] for w in words]
    hit = next(i for i in range(len(names)) if names[i:i + len(phrase)] == phrase)
    st = fe_struct(FE / f"{stem}.fe")
    bk = FB.breaks(FE / f"{stem}.fe")
    tg = np.load(TG / f"{stem}.npy")
    d = json.loads((DENSE / f"{stem}.json").read_text())
    pos = {2 * q["p"] + q["h"]: q for q in d["positions"]}
    model, stock = ({int(k): v for k, v in picks[stem][x].items()} for x in ("model", "stock"))
    m = [lgb.Booster(model_file=str(pdir / f"prop{k}.txt")) for k in range(5)]
    props = np.load(pdir / "unit_props.npy")
    byte = lambda s: 100.0 * 2 ** (s / 12.0)  # noqa: E731
    print(f"{'word':10} {'sound':5} | {'asked for: pitch s/m/e, len':^28} | {'2.1.5 unit':^22} | {'selector':^22} | {'stock':^22}")

    def show(u):
        if u < 0:
            return f"{'.':^22}"
        v = props[u, 3] > 0.5
        return f"{byte(props[u, 0]) if v else 0:4.0f} {byte(props[u, 1]) if v else 0:4.0f} {byte(props[u, 2]) if v else 0:4.0f} {np.exp(props[u, 4]):6.0f}  "

    for w, ph, _, _, p0 in words[hit:hit + len(phrase)]:
        for i, name in enumerate(ph):
            p = p0 + i
            _, cat, phr, edge = st[p]
            c = id_of.get(name, -1)
            ctx = [id_of.get(st[k][0], -1) if 0 <= k < len(st) and st[k][2] == phr else -2 for k in (p - 3, p - 2, p - 1, p + 1, p + 2, p + 3)]
            for h in (0, 1):
                s = 2 * p + h
                t = tg[s]
                x = np.array([[c, h, cat % 12, (cat // 12) % 5, (cat // 60) % 4, cat // 240, edge, *ctx, *bk[p].tolist(),
                               *(t[:4] if not np.isnan(t[0]) else [-1, -1, -1, -1])]], np.float32)
                pr = [float(b.predict(x)[0]) for b in m]
                q = pos.get(s)
                g = q["unit"] if q and q["conf"] >= 1.0 else -1
                v = pr[3] > 0.5
                print(f"{w if i == 0 and h == 0 else '':10} {name:4}{h} | {byte(pr[0]) if v else 0:4.0f} {byte(pr[1]) if v else 0:4.0f} {byte(pr[2]) if v else 0:4.0f} "
                      f"{np.exp(pr[4]):6.0f} voiced {pr[3]:4.2f} | {show(g)} | {show(model.get(s, -1))} | {show(stock.get(s, -1))}")


if __name__ == "__main__":
    main()
