"""What is the remaining gap made of? For every confident 2.1.5 half-phone of the test clips that the selector gets
wrong (and, for comparison, right), four independent questions:
  A. root cause: the selector leaves the path at one decision and then stays off it for a while. Each missed half-phone
     is charged to the decision that started its stretch: left where 2.1.5 stays / stayed where 2.1.5 leaves / landed on
     another unit / the stretch starts where 2.1.5's previous unit is unknown.
  B. is 2.1.5 itself consistent there? The same word between the same neighbours (break kinds included) in the 1,200
     training clips: does 2.1.5 play there what it usually plays, something else, or was the context never seen?
  C. did the learned targets point at 2.1.5's unit? At each root decision: is 2.1.5's unit nearer the predicted
     properties than the selector's pick, and what rank does it have among all units of the sound?
  D. is the selector's unit the SAME AUDIO under another number (a duplicate in the voice), or indistinguishable to the
     targets?
  MTCUF_DATA=/home/wags/Documents/mtcuf/data python gap_anatomy.py PICKS.json PROPS_DIR"""
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

import lightgbm as lgb
import numpy as np

sys.path.insert(0, "/home/wags/Documents/mtcuf")
from mtcuf import voicedb  # noqa: E402

import fe_breaks as FB  # noqa: E402
from break_forms import parse  # noqa: E402
from ccos_cmp import load  # noqa: E402
from prsl_audit import own_keys  # noqa: E402
from rank_fit import Voice  # noqa: E402
from tom_choice import ACOUSTIC, DENSE, FE, VD  # noqa: E402
from tom_decode import fe_struct  # noqa: E402

TG = Path("/home/wags/ctmp/s2lab/tgt/tom")


def pct(a, b):
    return f"{100 * a / max(b, 1):.1f}%"


def keys_of(words):
    """per word: (key with one neighbour, key with two), neighbours replaced by the break kind at a phrase edge"""
    out = []
    for wi, (w, ph, tone, brk, p0) in enumerate(words):
        def side(k):
            j, step = wi, (1 if k > 0 else -1)
            for _ in range(abs(k)):
                b = words[j][3] if step > 0 else (words[j - 1][3] if j > 0 else "start")
                if j + step < 0 or j + step >= len(words):
                    return "|clip"
                if b is not None:
                    return "|" + (words[j][2] if step > 0 else words[j - 1][2]) + " " + re.sub(r"pau\(p\?d\) ", "", b)
                j += step
            return words[j][0]
        k1 = (side(-1), w, tuple(ph), side(1))
        out.append((k1, (side(-2),) + k1 + (side(2),)))
    return out


def main():
    picks = json.loads(Path(sys.argv[1]).read_text())
    pdir = sys.argv[2]
    vo = Voice(VD)
    n = vo.n
    same_prev = np.r_[False, vo.file_idx[1:] == vo.file_idx[:-1]]
    cont = same_prev & (vo.flag_b != 0)
    labels, _ = load(next(VD.glob("*.vin")))
    id_of = {nm: i for i, nm in enumerate(labels) if nm}
    _, half = own_keys(vo)
    cls = vo.phone_center * 2 + np.where(half >= 0, half, 1)
    rng = np.random.default_rng(1)
    stems = sorted(p.stem for p in DENSE.glob("*.json") if (FE / f"{p.stem}.fe").exists())
    stems = rng.permutation(stems).tolist()
    # B: what 2.1.5 usually plays per word-in-context position, from the training clips
    usual1, usual2 = defaultdict(Counter), defaultdict(Counter)
    for stem in stems[:1200]:
        words, npn = parse(FE / f"{stem}.fe")
        d = json.loads((DENSE / f"{stem}.json").read_text())
        if d["n_phones"] != npn:
            continue
        unit = {2 * q["p"] + q["h"]: q["unit"] for q in d["positions"] if q["conf"] >= 1.0 and q["unit"] >= 0}
        for (k1, k2), (w, ph, tone, brk, p0) in zip(keys_of(words), words):
            for i in range(2 * len(ph)):
                u = unit.get(2 * p0 + i)
                if u is not None:
                    usual1[(k1, i)][u] += 1
                    usual2[(k2, i)][u] += 1
    # property models and unit properties (as target_probe.py)
    ac = np.nan_to_num(np.load(ACOUSTIC).astype(np.float64))
    st12 = lambda v: np.where(v > 20, 12 * np.log2(np.maximum(v, 1.0) / 100.0), 0.0)  # noqa: E731
    props = np.c_[st12(vo.f0_start.astype(float)), st12(vo.f0_mid.astype(float)), st12(vo.f0_end.astype(float)), (vo.f0_mid > 20).astype(float),
                  np.log(np.maximum(vo.dur_like.astype(float), 1.0)), ac]
    sd = np.load(f"{pdir}/sd.npy").astype(np.float64)
    models = [lgb.Booster(model_file=f"{pdir}/prop{k}.txt") for k in range(props.shape[1])]
    by_class = {int(c): np.flatnonzero(cls == c) for c in np.unique(cls)}
    st_, du_, _, _ = voicedb.units()
    pcm = voicedb.tom8()
    A, B, C, D = Counter(), defaultdict(lambda: [0, 0]), Counter(), Counter()
    CB = Counter()
    seen_roots = set()
    ranks = []
    tot = miss = 0
    for stem, d in picks.items():
        gold, model = ({int(k): v for k, v in d[x].items()} for x in ("gold", "model"))
        words, npn = parse(FE / f"{stem}.fe")
        st = fe_struct(FE / f"{stem}.fe")
        dn = json.loads((DENSE / f"{stem}.json").read_text())
        chunk = {2 * q["p"] + q["h"]: q["chunk"] for q in dn["positions"]}
        key_at = {}
        for (k1, k2), (w, ph, tone, brk, p0) in zip(keys_of(words), words):
            for i in range(2 * len(ph)):
                key_at[2 * p0 + i] = (k1, k2, i)
        bk, tg = FB.breaks(FE / f"{stem}.fe"), np.load(TG / f"{stem}.npy")
        roots = []
        bcat_of = {}
        for s in sorted(gold):
            g, m = gold[s], model.get(s, -1)
            if g < 0:
                continue
            tot += 1
            # B
            k1, k2, i = key_at.get(s, (None, None, 0))
            c2, c1 = usual2.get((k2, i)), usual1.get((k1, i))
            c = c2 or c1
            if not c:
                bcat = "context never seen in training"
            else:
                mode, cnt = c.most_common(1)[0]
                bcat = ("2.1.5 plays its usual unit for this context" if g == mode else
                        "2.1.5 plays something else than its usual unit here") + ("" if c2 else " (context known one word either side only)")
            B[bcat][0] += 1
            B[bcat][1] += m == g
            bcat_of[s] = bcat
            if m == g:
                continue
            miss += 1
            # A: walk back to where the selector's current run of consecutive units began; that landing is the decision
            t = s
            while model.get(t - 1, -9) == model.get(t, -1) - 1 and chunk.get(t - 1) == chunk.get(t) and cont[model[t]]:
                t -= 1
            gt, gtp = gold.get(t, -1), gold.get(t - 1, -1)
            first = chunk.get(t - 1) != chunk.get(t)
            if gt >= 0 and gt == model.get(t, -1):
                cause = "the selector landed right, then stayed on where 2.1.5 leaves"
            elif gt < 0:
                cause = "the selector's run begins where 2.1.5's own unit is unknown" + (" (first sound after a pause)" if first else "")
            elif first:
                cause = "wrong landing on the first sound after a pause"
            elif gtp >= 0 and gt == gtp + 1 and cont[gt]:
                cause = "the selector left a recording that 2.1.5 stays on"
            else:
                cause = "wrong landing where 2.1.5 changes recording too" if gtp >= 0 else "wrong landing, 2.1.5's unit before it unknown"
            if (stem, t) not in seen_roots and gt >= 0 and gt != model.get(t, -1):
                seen_roots.add((stem, t))
                roots.append((t, gt, model.get(t, -1), bcat_of.get(t, bcat)))
            A[cause] += 1
            # D
            if du_[g] == du_[m] and np.array_equal(np.asarray(pcm[st_[g]:st_[g] + du_[g]]), np.asarray(pcm[st_[m]:st_[m] + du_[m]])):
                D["identical audio under another unit number"] += 1
            elif (((props[g] - props[m]) / sd) ** 2).sum() < 4.0:
                D["a different recording the targets cannot tell apart (distance under 2)"] += 1
            else:
                D["a clearly different unit"] += 1
        # C at the root decisions of this clip
        if roots:
            X = np.zeros((len(roots), 13 + FB.NB + 4), np.float32)
            for r, (s, g, m, _) in enumerate(roots):
                p, h = s // 2, s % 2
                name, cat, phr, edge = st[p]
                cx = [id_of.get(st[k][0], -1) if 0 <= k < len(st) and st[k][2] == phr else -2 for k in (p - 3, p - 2, p - 1, p + 1, p + 2, p + 3)]
                t = tg[s]
                X[r] = [id_of.get(name, -1), h, cat % 12, (cat // 12) % 5, (cat // 60) % 4, cat // 240, edge, *cx, *bk[p],
                        *(t[:4] if not np.isnan(t[0]) else [-1, -1, -1, -1])]
            P = np.stack([mm.predict(X, num_threads=4) for mm in models], axis=1)
            for r, (s, g, m, bc) in enumerate(roots):
                if m < 0 or cls[m] != cls[g]:
                    C["the selector's unit is not even this sound / none"] += 1
                    continue
                cand = by_class[int(cls[g])]
                dist = (((props[cand] - P[r]) / sd) ** 2).sum(1)
                dg, dm = dist[cand == g][0], dist[cand == m][0]
                rk = int((dist < dg).sum())
                ranks.append(rk)
                cc = ("targets point at 2.1.5's unit (it is the nearest of all); the search chose otherwise" if rk == 0 else
                      "2.1.5's unit is nearer the targets than the selector's, but not the nearest" if dg < dm else
                      "the selector's unit is nearer the targets than 2.1.5's")
                C[cc] += 1
                CB[(bc.split(" (")[0], cc)] += 1
    print(f"{tot} confident 2.1.5 half-phones in {len(picks)} test clips; the selector misses {miss} ({pct(miss, tot)})\n")
    print("A. what started each missed stretch (share of the missed half-phones):")
    for k, v in A.most_common():
        print(f"   {pct(v, miss):>6}  {k}")
    print("\nB. is 2.1.5 itself doing its usual thing there? (share of all half-phones; selector right within; share of the misses)")
    for k, (a, b) in sorted(B.items(), key=lambda kv: -kv[1][0]):
        print(f"   {pct(a, tot):>6}  selector right {pct(b, a):>6}  holds {pct(a - b, miss):>6} of the misses   {k}")
    nroot = sum(C.values())
    print(f"\nC. at the {nroot} decisions that start a missed stretch, where did the learned targets point?")
    for k, v in C.most_common():
        print(f"   {pct(v, nroot):>6}  {k}")
    rk = np.array(ranks)
    print(f"   rank of 2.1.5's unit by distance to the targets at those decisions: first {pct((rk == 0).sum(), len(rk))}, in the first 3 {pct((rk < 3).sum(), len(rk))}, "
          f"first 10 {pct((rk < 10).sum(), len(rk))}, beyond 50 {pct((rk >= 50).sum(), len(rk))}")
    print("   the same, by whether 2.1.5 is doing its usual thing at that decision (count of wrong landings):")
    for bc in sorted({k[0] for k in CB}):
        tt = sum(v for k, v in CB.items() if k[0] == bc)
        print(f"      {bc} ({tt}): " + "; ".join(f"{k[1][:46]}… {pct(v, tt)}" for k, v in sorted(CB.items(), key=lambda kv: -kv[1]) if k[0] == bc))
    print("\nD. what the selector played instead (share of the missed half-phones):")
    for k, v in D.most_common():
        print(f"   {pct(v, miss):>6}  {k}")


if __name__ == "__main__":
    main()
