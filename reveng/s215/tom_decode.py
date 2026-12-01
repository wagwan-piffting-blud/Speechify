"""Free-running test of the learned 2.1.5 scorer on Tom: no stretch boundaries given.
  1. A unit-level model (LightGBM, binary) learns "is this the unit 2.1.5 plays in this slot" from general features
     only: context cost per neighbour slot (voice's ccos) and exact-match flags, vendor position labels against the
     slot's position category, the unit's own fields and acoustics, the slot's description. No unit identities.
  2. A search over each stretch of slots: cost = sum of unit costs (minus the model's log-odds) + a flat penalty per
     recording change that depends only on the boundary type (inside a phone / phone boundary / syllable / word).
     Staying on a recording is free. The four penalties are tuned on a few development clips.
  3. Exact match against the mtcuf dense gold (confidence >= 1) on separate test clips, next to stock 3.0.5.
  source tom_env.sh; python tom_decode.py [--train 300] [--dev 8] [--test 24] [--k 300] [--no-stock]"""
import json
import os
import re
import sys
from pathlib import Path

import lightgbm as lgb
import numpy as np

sys.path.insert(0, "/home/wags/Documents/Speechify/reveng/spfy4/tools/voicebuild")
import vb_vin as V  # noqa: E402

from ccos_cmp import load  # noqa: E402
from ccos_file import runtime  # noqa: E402
from offer_probe import unit_phone_names as phone_names  # noqa: E402
from prsl_audit import own_keys  # noqa: E402
from rank_fit import Voice  # noqa: E402
from tom_choice import ACOUSTIC, DENSE, FE, SP, VD, arg  # noqa: E402

TEXTS = Path(os.environ.get("S215_CLIPS", "/mnt/d/__crs/wayback_by_speaker/tom"))
EDGE = ("inside a phone", "phone boundary", "syllable boundary", "word boundary")


def fe_struct(path):
    """Per phone of the .fe: (name, position category, phrase id, boundary before it: 3 word, 2 syllable, 1 none)."""
    out, phrase, words = [], -1, []
    for tok in re.findall(r"\{|\}|<[^>]*>", path.read_text(encoding="utf-8", errors="replace")):
        if tok == "{":
            phrase += 1
            words = []
        elif tok == "}":
            total = sum(len(w) for w in words)
            si = 0
            for wi, w in enumerate(words):
                wip = 0 if len(words) == 1 else 1 if wi == 0 else 3 if wi == len(words) - 1 else 2
                for k, (stress, acc, tone, phones) in enumerate(w):
                    siw = 0 if len(w) == 1 else 1 if k == 0 else 3 if k == len(w) - 1 else 2
                    sip = 0 if total == 1 else 1 if si == 0 else 3 if si == total - 1 else 4 if si == total - 2 else 2
                    cat = ((siw * 4 + wip) * 5 + sip) * 12 + min(stress, 2) * 2 + acc + 6 * tone
                    out += [(p, cat, phrase, (3 if k == 0 else 2) if i == 0 else 1) for i, p in enumerate(phones)]
                    si += 1
            words = []
        else:
            body = tok[tok.find("[") + 1:tok.rfind("]")] if "[" in tok else ""
            syls = []
            for t in body.split():
                m = re.match(r"\.(\d)(.*)", t)
                if m:
                    syls.append((int(m[1]), int("," in m[2]), int(";" in m[2]), []))
                elif "(p" in t:
                    if not syls:
                        syls.append((0, 0, 0, []))
                    syls[-1][3].append(t[:t.index("(")])
            syls = [s for s in syls if s[3]]
            if syls:
                words.append(syls)
    return out


def main():
    n_train, n_dev, n_test, K = int(arg("--train", 300)), int(arg("--dev", 8)), int(arg("--test", 24)), int(arg("--k", 300))
    vo = Voice(VD)
    n = vo.n
    r = V.Riff(V.read_encoded(next(VD.glob("*.vin"))))
    ver, data = V.unit_version(r)
    stride = V.UNIT_LAYOUT[ver]["size"]
    off = {name: o for name, o, _ in V.UNIT_FIELDS[ver]}["phone_ctx"]
    ctx = np.frombuffer(data, np.uint8, n * stride).reshape(n, stride)[:, off:off + 4].astype(np.int64)
    labels, raw = load(next(VD.glob("*.vin")))
    T = runtime(raw)
    nl = len(labels)
    names = phone_names(VD)
    lab_of = {p: labels.index(nm) for p, nm in names.items() if nm in labels}
    id_of = {nm: p for p, nm in names.items()}
    pau = labels.index("pau") if "pau" in labels else -1
    # own_keys leaves the first and last phone of every recording without a key; the class must not depend on it.
    # A single half-phone only occurs at the start of a fragment and is the second half of its phone.
    _, half = own_keys(vo)
    cls = vo.phone_center * 2 + np.where(half >= 0, half, 1)
    by_class = {int(c): np.flatnonzero(cls == c) for c in np.unique(cls[cls >= 0])}
    same_prev = np.r_[False, vo.file_idx[1:] == vo.file_idx[:-1]]
    starts = np.flatnonzero(~same_prev)
    flen = np.diff(np.r_[starts, n])
    pos_in = np.arange(n) - np.repeat(starts, flen)
    rlen = np.repeat(flen, flen)
    ac = np.nan_to_num(np.load(ACOUSTIC).astype(np.float64))

    def zclass(v, valid=None):
        out = np.zeros(n, np.float32)
        for c, m in by_class.items():
            if valid is not None:
                m = m[valid[m]]
            if len(m) > 5:
                out[m] = (v[m] - v[m].mean()) / (v[m].std() + 1e-9)
        return out

    ucols = [(vo.context_cost > 0).astype(np.float32), zclass(vo.f0_mid.astype(float), vo.f0_mid > 0),
             zclass(vo.f0_start.astype(float), vo.f0_start > 0), zclass(vo.f0_end.astype(float), vo.f0_end > 0),
             zclass(vo.dur_like.astype(float)), (vo.f0_mid > 0).astype(np.float32), pos_in.astype(np.float32),
             (rlen - 1 - pos_in).astype(np.float32), rlen.astype(np.float32), (vo.flag_b != 0).astype(np.float32)]
    ucols += [getattr(vo, k).astype(np.float32) for k in SP] + [zclass(ac[:, d]) for d in range(ac.shape[1])]
    U = np.stack(ucols, axis=1)
    sp = [np.clip(getattr(vo, k), 0, 15) for k in SP]
    rng = np.random.default_rng(1)
    stems = sorted(p.stem for p in DENSE.glob("*.json") if (FE / f"{p.stem}.fe").exists())
    stems = rng.permutation(stems).tolist()
    sets = {"train": stems[:n_train], "dev": stems[n_train:n_train + n_dev], "test": stems[n_train + n_dev:n_train + n_dev + n_test]}

    def clip(stem):
        """-> (fe structure, [segments]); a segment = consecutive slots [(slot index, gold unit or -1)]."""
        st = fe_struct(FE / f"{stem}.fe")
        d = json.loads((DENSE / f"{stem}.json").read_text())
        if len(st) != d["n_phones"]:
            return None, []
        segs, cur = [], []
        for q in d["positions"]:
            s = 2 * q["p"] + q["h"]
            g = q["unit"] if q["conf"] >= 1.0 and 0 <= q["unit"] < n else -1
            if cur and (s != cur[-1][0] + 1 or q["chunk"] != cur[-1][2]):
                segs.append(cur)
                cur = []
            cur.append((s, g, q["chunk"]))
        if cur:
            segs.append(cur)
        return st, [s for s in segs if len(s) >= 2]

    def target(st, s):
        """Slot s -> (class, [l2, l1, r1, r2] ccos labels or -1, position category, boundary type)."""
        p, h = s // 2, s % 2
        name, cat, phrase, edge = st[p]
        c = id_of[name] * 2 + h if name in id_of else -1
        tl = []
        for q in (p - 2, p - 1, p + 1, p + 2):
            if 0 <= q < len(st) and st[q][2] == phrase:
                tl.append(labels.index(st[q][0]) if st[q][0] in labels else -1)
            else:
                tl.append(pau)
        return c, tl, cat, (0 if h == 1 else edge)

    cont = same_prev & (vo.flag_b != 0)
    EXT = 0 if "--no-extent" in sys.argv else 16
    slot_cache = {}

    def slot_classes(st):
        """Target class and phrase per slot of a clip (class -1 where the phone has no units)."""
        k = id(st)
        if k not in slot_cache:
            tc = np.array([id_of.get(nm, -1) * 2 + h if nm in id_of else -1 for nm, _, _, _ in st for h in (0, 1)])
            slot_cache[k] = (tc, np.repeat([ph for _, _, ph, _ in st], 2))
        return slot_cache[k]

    def extents(st, s, units):
        """How many slots to the left / right the unit's own recording keeps saying what the front end asks for."""
        tc, phr = slot_classes(st)
        out = np.zeros((len(units), 2), np.float32)
        for side, d in ((0, -1), (1, 1)):
            alive = np.ones(len(units), bool)
            for i in range(1, EXT + 1):
                t = s + d * i
                if t < 0 or t >= len(tc) or phr[t] != phr[s] or tc[t] < 0:
                    break
                u = units + d * i
                ok = (u >= 0) & (u < n)
                uc = np.clip(u, 0, n - 1)
                ok &= alive & (cls[uc] == tc[t]) & (cont[np.clip(uc + 1, 0, n - 1)] if d < 0 else cont[uc])
                out[:, side] += ok
                alive = ok
                if not alive.any():
                    break
        return out

    def feats(c, tl, cat, h, units, st=None, s=0):
        f = np.zeros((len(units), 14 + U.shape[1] + 6 + 3), np.float32)
        if EXT and st is not None:
            e = extents(st, s, units)
            f[:, -3:-1] = e
            f[:, -1] = e.sum(1)
        hcc = (c & 1) * nl + lab_of[c // 2]
        for k in range(4):
            if tl[k] >= 0:
                cu = ctx[units, k]
                ok = cu < nl
                f[:, k] = np.where(ok, T[hcc, k, tl[k], np.minimum(cu, nl - 1)], 0.0)
                f[:, 4 + k] = cu == tl[k]
        f[:, 8] = f[:, 1] + f[:, 2]
        f[:, 9] = f[:, 5] + f[:, 6]
        for fi in range(len(SP)):
            f[:, 10 + fi] = llr[fi, cat, sp[fi][units]]
        f[:, 14:14 + U.shape[1]] = U[units]
        f[:, 14 + U.shape[1]:14 + U.shape[1] + 6] = [c, h, cat % 12, (cat // 12) % 5, (cat // 60) % 4, cat // 240]
        return f

    def shortlist(c, tl, k):
        units = by_class[c]
        hcc = (c & 1) * nl + lab_of[c // 2]
        cost = np.zeros(len(units), np.float32)
        for q in (1, 2):
            if tl[q] >= 0:
                cu = ctx[units, q]
                cost += np.where(cu < nl, T[hcc, q, tl[q], np.minimum(cu, nl - 1)], 0.0)
        return units if len(units) <= k else units[np.argpartition(cost, k - 1)[:k]]

    # position-label tables and training rows
    loaded = {name: [(s, *clip(s)) for s in ss] for name, ss in sets.items()}
    counts = np.ones((len(SP), 960, 16))
    for _, st, segs in loaded["train"]:
        for seg in segs:
            for s, g, _ in seg:
                if g >= 0:
                    for fi in range(len(SP)):
                        counts[fi, st[s // 2][1], sp[fi][g]] += 1
    marg = np.stack([np.bincount(x, minlength=16) + 1.0 for x in sp])
    llr = (np.log(counts / counts.sum(2, keepdims=True)) - np.log(marg / marg.sum(1, keepdims=True))[:, None, :]).astype(np.float32)
    X, y, grp = [], [], []
    for ci, (_, st, segs) in enumerate(loaded["train"]):
        gold = [(s, g) for seg in segs for s, g, _ in seg if g >= 0]
        for i in rng.permutation(len(gold))[:int(arg("--per-clip", 250))]:
            s, g = gold[i]
            c, tl, cat, _ = target(st, s)
            if c < 0 or c not in by_class or cls[g] != c or c // 2 not in lab_of:
                continue
            hard = shortlist(c, tl, K)
            neg = np.r_[rng.choice(hard, min(20, len(hard)), replace=False), rng.choice(by_class[c], min(20, len(by_class[c])), replace=False)]
            neg = neg[neg != g]
            X.append(feats(c, tl, cat, s % 2, np.r_[g, neg], st, s))
            y.append(np.r_[1, np.zeros(len(neg), np.int8)])
            grp.append(ci)
    if arg("--load-model", ""):
        model = lgb.Booster(model_file=arg("--load-model", ""))
        print(f"unit model loaded from {arg('--load-model', '')}", flush=True)
    else:
        Xa, ya = np.concatenate(X), np.concatenate(y)
        va = np.repeat(np.array(grp) % 10 == 0, [len(v) for v in y])
        model = lgb.train({"objective": "binary", "num_leaves": 63, "learning_rate": 0.05, "min_data_in_leaf": 40,
                           "feature_fraction": 0.8, "verbose": -1, "num_threads": 12},
                          lgb.Dataset(Xa[~va], ya[~va]), 1200, valid_sets=[lgb.Dataset(Xa[va], ya[va])],
                          callbacks=[lgb.early_stopping(50, verbose=False)])
        print(f"unit model: {len(y)} training slots from {len(loaded['train'])} clips, {len(Xa)} rows, {Xa.shape[1]} features, "
              f"{model.best_iteration} trees", flush=True)
        del Xa
        if arg("--save-model", ""):
            model.save_model(arg("--save-model", ""), num_iteration=model.best_iteration)
    del X

    def prepare(st, seg):
        """Candidates and unit costs per slot of a segment; None where the slot has no usable class."""
        out, prev = [], None
        for s, g, _ in seg:
            c, tl, cat, edge = target(st, s)
            if c < 0 or c not in by_class or c // 2 not in lab_of:
                out.append(None)
                prev = None
                continue
            cand = shortlist(c, tl, K)
            if prev is not None:
                nx = prev + 1
                nx = nx[(nx < n)]
                nx = nx[(cls[nx] == c) & same_prev[nx]]
                cand = np.union1d(cand, nx)
            else:
                cand = np.sort(cand)
            cost = -model.predict(feats(c, tl, cat, s % 2, cand, st, s), raw_score=True).astype(np.float32)
            out.append((cand, cost, edge, g, s, c))
            prev = cand
        return out

    def can_stay(g, c):
        """The recording really goes on after unit g with a unit of class c (no hole, same recording)."""
        return g + 1 < n and same_prev[g + 1] and vo.flag_b[g + 1] != 0 and cls[g + 1] == c

    def decode(prep, J, force=False):
        """Min-cost path; staying on a recording is free, changing costs J[boundary type]. -> picked unit per slot.
        force: between two slots that both have a gold unit, stay exactly where 2.1.5 stays and change exactly
        where it changes (2.1.5's cut points given, the recordings still chosen by the model)."""
        picks = [-1] * len(prep)
        i = 0
        while i < len(prep):
            if prep[i] is None:
                i += 1
                continue
            j = i
            while j + 1 < len(prep) and prep[j + 1] is not None:
                j += 1
            full = np.full(n + 1, np.inf, np.float32)
            bps, D = [], None
            for k in range(i, j + 1):
                cand, cost, edge, g = prep[k][:4]
                if D is None:
                    D = cost.copy()
                    bps.append(None)
                else:
                    pc = prep[k - 1][0]
                    full[pc] = D
                    cont = np.where(same_prev[cand], full[cand - 1], np.inf)
                    am = int(np.argmin(D))
                    jump = D[am] + J[edge]
                    gp = prep[k - 1][3]
                    if force and g >= 0 and gp >= 0:
                        if g == gp + 1 and same_prev[g]:
                            if np.isfinite(cont).any():
                                jump = np.inf
                        else:
                            cont = np.full(len(cand), np.inf, np.float32)
                            jump = D[am]
                    bps.append(np.where(cont <= jump, cand - 1, pc[am]))
                    full[pc] = np.inf
                    D = cost + np.minimum(cont, jump)
            u = int(prep[j][0][int(np.argmin(D))])
            for k in range(j, i - 1, -1):
                picks[k] = u
                if bps[k - i] is not None:
                    u = int(bps[k - i][int(np.searchsorted(prep[k][0], u))])
            i = j + 1
        return picks

    def score(preps, J):
        hit = tot = offered = 0
        types = np.zeros(4)
        for prep in preps:
            picks = decode(prep, J)
            for k, pz in enumerate(prep):
                if pz is None:
                    continue
                if pz[3] >= 0:
                    tot += 1
                    hit += picks[k] == pz[3]
                    offered += bool(np.isin(pz[3], pz[0]))
                if k and picks[k - 1] >= 0 and picks[k] != picks[k - 1] + 1:
                    types[pz[2]] += 1
        return hit, tot, offered, types

    dev = [prepare(st, seg) for _, st, segs in loaded["dev"] if st for seg in segs]
    J = np.array([8.0, 4.0, 3.0, 2.0])
    best = score(dev, J)[0]
    for _ in range(3):
        for q in list(range(4)) + [-1]:
            for mult in (0.5, 0.7, 1.4, 2.0):
                J2 = J.copy()
                if q < 0:
                    J2 *= mult
                else:
                    J2[q] *= mult
                h = score(dev, J2)[0]
                if h > best:
                    best, J = h, J2
    hd, td, od, _ = score(dev, J)
    print(f"recording-change penalties tuned on {len(loaded['dev'])} dev clips: " + ", ".join(f"{EDGE[q]} {J[q]:.2f}" for q in range(4))
          + f"   (dev exact {100 * hd / td:.1f}%)", flush=True)
    test = {stem: [prepare(st, seg) for seg in segs] for stem, st, segs in loaded["test"] if st}
    h, t, o, types = score([p for ps in test.values() for p in ps], J)
    print(f"TEST, {len(test)} clips, {t} gold half-phones: learned scorer + free search plays 2.1.5's unit {100 * h / t:.1f}%; "
          f"2.1.5's unit among the candidates {100 * o / t:.1f}%")
    print("   where it changes recording: " + ", ".join(f"{EDGE[q]} {100 * types[q] / max(types.sum(), 1):.0f}%" for q in range(4)))
    h0, t0, _, _ = score([p for ps in test.values() for p in ps], np.zeros(4))
    print(f"   with no penalty for changing recording (unit model alone): {100 * h0 / t0:.1f}%")

    # 2.1.5's own cut points: does it leave a recording only when the recording runs out?
    stay = np.zeros((4, 2))
    leave = np.zeros((4, 2))
    for ps in test.values():
        for prep in ps:
            for k in range(1, len(prep)):
                if prep[k] is None or prep[k - 1] is None or prep[k][3] < 0 or prep[k - 1][3] < 0:
                    continue
                gp, g, e = prep[k - 1][3], prep[k][3], prep[k][2]
                ok = int(can_stay(gp, prep[k][5]))
                if g == gp + 1 and same_prev[g]:
                    stay[e, ok] += 1
                else:
                    leave[e, ok] += 1
    tl_ = leave.sum()
    print(f"   2.1.5's own recording changes on these clips: {int(tl_)}; the recording could not go on (it ends, has a hole, or its "
          f"next sound is the wrong one) at {100 * leave[:, 0].sum() / max(tl_, 1):.1f}% of them")
    print("   where the recording could go on, 2.1.5 stays: " + ", ".join(
        f"{EDGE[q]} {100 * stay[q, 1] / max(stay[q, 1] + leave[q, 1], 1):.1f}% of {int(stay[q, 1] + leave[q, 1])}" for q in range(4)))

    # 2.1.5's own stretches, one at a time: among the recordings that can play the whole stretch, is 2.1.5's the cheapest?
    buckets = {}
    for ps in test.values():
        for prep in ps:
            k = 0
            while k < len(prep):
                if prep[k] is None or prep[k][3] < 0:
                    k += 1
                    continue
                e = k
                while e + 1 < len(prep) and prep[e + 1] is not None and prep[e + 1][3] == prep[e][3] + 1 and same_prev[prep[e + 1][3]]:
                    e += 1
                left = k > 0 and prep[k - 1] is not None and prep[k - 1][3] >= 0
                right = e + 1 < len(prep) and prep[e + 1] is not None and prep[e + 1][3] >= 0
                if left and right:
                    cand, tot_c = prep[k][0], prep[k][1].astype(np.float64).copy()
                    alive = np.ones(len(cand), bool)
                    for i in range(1, e - k + 1):
                        c2 = prep[k + i][0]
                        u = cand + i
                        ix = np.minimum(np.searchsorted(c2, u), len(c2) - 1)
                        ok = (c2[ix] == u) & (u < n)
                        ok &= same_prev[np.minimum(u, n - 1)]
                        alive &= ok
                        tot_c += np.where(ok, prep[k + i][1][ix], 0.0)
                    g = prep[k][3]
                    L = e - k + 1
                    b = buckets.setdefault("1" if L == 1 else "2-3" if L <= 3 else "4-7" if L <= 7 else "8-15" if L <= 15 else "16+", np.zeros(6))
                    b[0] += 1
                    b[1] += L
                    b[5] += alive.sum()
                    gi = np.flatnonzero(cand == g)
                    if len(gi) and alive[gi[0]]:
                        b[2] += 1
                        best = cand[alive][np.argmin(tot_c[alive])]
                        b[3] += best == g
                        b[4] += L * (best == g)
                k = e + 1
    print("2.1.5'S OWN STRETCHES (a change of recording on both sides), unit model summed over the stretch:")
    tot_b = np.zeros(6)
    for name in ("1", "2-3", "4-7", "8-15", "16+"):
        if name in buckets:
            b = buckets[name]
            tot_b += b
            print(f"   {name:>5} half-phones: {int(b[0]):5} stretches, {b[5] / b[0]:6.1f} recordings can play it; 2.1.5's is among them "
                  f"{100 * b[2] / b[0]:5.1f}%, and is the cheapest {100 * b[3] / b[0]:5.1f}% (of those where it is offered {100 * b[3] / max(b[2], 1):5.1f}%)")
    print(f"   all: {int(tot_b[0])} stretches, {int(tot_b[1])} half-phones; cheapest {100 * tot_b[3] / max(tot_b[0], 1):.1f}% of stretches, "
          f"{100 * tot_b[4] / max(tot_b[1], 1):.1f}% of half-phones; offered {100 * tot_b[2] / max(tot_b[0], 1):.1f}%")

    modes = {"free search": lambda prep: decode(prep, J), "2.1.5's cut points given": lambda prep: decode(prep, J, True)}
    picks = {m: {} for m in modes}
    gold = {}
    for stem, st, segs in loaded["test"]:
        if not st:
            continue
        wid = np.cumsum([e == 3 for _, _, _, e in st])
        gold[stem] = ({s: g for seg in segs for s, g, _ in seg}, wid)
        for m, fn in modes.items():
            d = {}
            for seg, prep in zip(segs, test[stem]):
                for (s, _, _), u in zip(seg, fn(prep)):
                    d[s] = u
            picks[m][stem] = d

    def tally(name, pk, only=None):
        hit = tot = wh = wt = cuts = pairs = 0
        for stem, (g, wid) in gold.items():
            if stem not in pk or (only is not None and stem not in only):
                continue
            d = pk[stem]
            for s, u in g.items():
                if u >= 0:
                    tot += 1
                    hit += d.get(s, -1) == u
                if u >= 0 and g.get(s - 1, -1) >= 0 and d.get(s, -1) >= 0 and d.get(s - 1, -1) >= 0:
                    pairs += 1
                    cuts += d[s] != d[s - 1] + 1
            for w in np.unique(wid):
                ss = [2 * p + h for p in np.flatnonzero(wid == w) for h in (0, 1)]
                if len(ss) >= 4 and all(g.get(s, -1) >= 0 for s in ss):
                    wt += 1
                    wh += all(d.get(s, -1) == g[s] for s in ss)
        print(f"   {name:34} exact unit {100 * hit / max(tot, 1):5.1f}% of {tot}   whole word exact {100 * wh / max(wt, 1):5.1f}% of {wt} "
              f"words   recording changes per 100 half-phones {100 * cuts / max(pairs, 1):.1f}")

    print("PER WORD (words whose every half-phone has a confident 2.1.5 unit):")
    tally("2.1.5 itself (gold)", {k: v[0] for k, v in gold.items()})
    for m in modes:
        tally("learned, " + m, picks[m])
    if "--no-stock" not in sys.argv:
        import donna_census as DC
        stock = {}
        for stem, st, segs in loaded["test"]:
            if not st:
                continue
            text = DC.crs_times((TEXTS / f"{stem}.txt").read_text(encoding="utf-8", errors="replace"))
            _, slots = DC.render(VD, text, {})
            if len(slots) != 2 * len(st):
                continue
            stock[stem] = {s: slots[s]["played"] for s in range(len(slots))}
        print(f"SAME CLIPS AS STOCK 3.0.5 ALIGNS ON ({len(stock)} of {len(gold)}):")
        tally("stock 3.0.5, no pins", stock)
        for m in modes:
            tally("learned, " + m, picks[m], stock)


if __name__ == "__main__":
    main()
