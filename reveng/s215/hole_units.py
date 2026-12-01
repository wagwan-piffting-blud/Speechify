"""P1 of the restore plan: cut each accepted gap into its half-phone units (whole ms, summing to the gap's length).
Which sounds: the text of the clip (the half-phones between the two pinned units). How long each: two candidate
rules, both scaled to the gap's exact length
  A  the learned 2.1.5 length target (props400M, property 4), i.e. how long 2.1.5's own unit of that half-phone is
  B  stock 3.0.5's duration target
Gate before use: the same rule applied to stretches whose boundaries ARE known (runs of 6+ consecutive confident
units of one recording in the same clips, inner boundaries hidden) must reproduce them; the error is printed and
the better rule is used.
-> OUT/p1.json: per gap [{phone, half, start_ms, dur_ms}] relative to the gap's start.
  source tom_env.sh; MTCUF_DATA=/home/wags/Documents/mtcuf/data python hole_units.py [P0_DIR]"""
import json
import sys
from pathlib import Path

import lightgbm as lgb
import numpy as np

sys.path.insert(0, "/home/wags/Documents/mtcuf")
from mtcuf import voicedb  # noqa: E402

import fe_breaks as FB  # noqa: E402
from ccos_cmp import load  # noqa: E402
from tom_choice import DENSE, FE, VD  # noqa: E402
from tom_decode import fe_struct  # noqa: E402

TG = Path("/home/wags/ctmp/s2lab/tgt/tom")
PROPS = Path("/home/wags/ctmp/s2lab/fit/props400M")


def split(weights, total_ms):
    """whole-ms lengths in proportion to weights, each at least 1 ms, summing to total_ms"""
    w = np.maximum(np.asarray(weights, float), 1e-6)
    edges = np.round(np.cumsum(w) / w.sum() * total_ms).astype(int)
    edges = np.maximum(edges, np.arange(1, len(w) + 1))
    edges[-1] = total_ms
    for i in range(len(edges) - 2, -1, -1):
        edges[i] = min(edges[i], edges[i + 1] - 1)
    return np.diff(np.r_[0, edges])


class Lengths:
    """per clip: its sounds, its labelled slots, and each slot's length by rule A and rule B"""

    def __init__(self):
        labels, _ = load(next(VD.glob("*.vin")))
        self.id_of = {nm: i for i, nm in enumerate(labels) if nm}
        self.model = lgb.Booster(model_file=str(PROPS / "prop4.txt"))
        self.cache = {}

    def clip(self, stem):
        if stem not in self.cache:
            id_of = self.id_of
            st = fe_struct(FE / f"{stem}.fe")
            d = json.loads((DENSE / f"{stem}.json").read_text())
            bk = FB.breaks(FE / f"{stem}.fe")
            tg = np.load(TG / f"{stem}.npy")
            pos = {2 * q["p"] + q["h"]: q for q in d["positions"]}
            X = []
            for s in range(2 * len(st)):
                p, h = divmod(s, 2)
                name, cat, phr, edge = st[p]
                ctx = [id_of.get(st[k][0], -1) if 0 <= k < len(st) and st[k][2] == phr else -2 for k in (p - 3, p - 2, p - 1, p + 1, p + 2, p + 3)]
                t = tg[s]
                X.append([id_of.get(name, -1), h, cat % 12, (cat // 12) % 5, (cat // 60) % 4, cat // 240, edge, *ctx, *bk[p].tolist(),
                          *(t[:4] if not np.isnan(t[0]) else [-1, -1, -1, -1])])
            la = np.exp(self.model.predict(np.array(X, np.float32)))
            lb = np.where(np.isnan(tg[:, 0]) | (tg[:, 0] <= 0), 80.0, tg[:, 0])
            self.cache[stem] = (st, pos, la, lb)
        return self.cache[stem]


def main():
    p0 = Path(sys.argv[1] if len(sys.argv) > 1 else "/home/wags/ctmp/s2lab/restore/p0")
    rows = [r for r in json.loads((p0 / "p0.json").read_text()) if r["status"] == "ok"]
    du = voicedb.units()[1].astype(np.int64) // 8
    st8 = voicedb.units()[0].astype(np.int64)
    clip = Lengths().clip

    # the gate: hide the inner boundaries of known runs and predict them
    err = {"A": [], "B": []}
    for stem in sorted({r["ref_stem"] for r in rows}):
        st, pos, la, lb = clip(stem)
        ss = sorted(pos)
        i = 0
        while i < len(ss):
            j = i
            while (j + 1 < len(ss) and ss[j + 1] == ss[j] + 1 and pos[ss[j + 1]]["conf"] >= 1 and pos[ss[j]]["conf"] >= 1
                   and pos[ss[j + 1]]["unit"] == pos[ss[j]]["unit"] + 1 and st8[pos[ss[j]]["unit"]] + 8 * du[pos[ss[j]]["unit"]] == st8[pos[ss[j + 1]]["unit"]]):
                j += 1
            if j - i + 1 >= 6:
                sl = ss[i:j + 1]
                true = np.array([du[pos[s]["unit"]] for s in sl])
                for nm, w in (("A", la[sl]), ("B", lb[sl])):
                    err[nm] += np.abs(np.cumsum(split(w, int(true.sum())))[:-1] - np.cumsum(true)[:-1]).tolist()
            i = j + 1
    for nm, what in (("A", "learned 2.1.5 length target"), ("B", "stock 3.0.5 duration target")):
        e = np.array(err[nm])
        print(f"rule {nm} ({what}): {len(e)} hidden boundaries; error ms median {np.median(e):.1f}, mean {e.mean():.1f}, 90% within {np.percentile(e, 90):.0f}, worse than 20 ms {100 * np.mean(e > 20):.1f}%")
    use = "A" if np.median(err["A"]) <= np.median(err["B"]) else "B"
    print(f"using rule {use}")
    out = []
    for r in rows:
        st, pos, la, lb = clip(r["ref_stem"])
        s = next((x for x, q in pos.items() if q["unit"] == r["unit"] and q["conf"] >= 1 and pos.get(x + r["k"] + 1, {"unit": -1})["unit"] == r["unit"] + 1), None)
        if s is None:
            print(f"{r['rec']} {r['unit']}: the reference clip no longer shows the play; skipped")
            continue
        sl = list(range(s + 1, s + r["k"] + 1))
        H = r["hole"] // 8
        if H < r["k"]:
            print(f"{r['rec']} {r['unit']}: {H} ms cannot hold {r['k']} units; skipped")
            continue
        d = split((la if use == "A" else lb)[sl], H)
        units, t = [], 0
        for x, dur in zip(sl, d):
            units.append({"phone": st[x // 2][0], "half": x % 2, "start_ms": int(t), "dur_ms": int(dur), "slot": int(x)})
            t += int(dur)
        out.append({"rec": r["rec"], "unit": r["unit"], "k": r["k"], "hole_ms": H, "source": r["source"], "plays": r["plays"], "ref_stem": r["ref_stem"], "units": units})
        print(f"{r['rec']:15} {r['unit']:7d} {H:4d} ms: " + " ".join(f"{u['phone']}{'LR'[u['half']]}:{u['dur_ms']}" for u in units))
    (p0.parent / "p1.json").write_text(json.dumps(out))
    print(f"{len(out)} gaps cut into {sum(len(g['units']) for g in out)} units -> {p0.parent / 'p1.json'}")


if __name__ == "__main__":
    main()
