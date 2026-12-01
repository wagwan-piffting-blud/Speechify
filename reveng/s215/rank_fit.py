"""Fit 3.0.5's selection weights to 2.1.5 Donna's own choices (conditional logit, pseudo-likelihood: each slot's
choice is scored with Donna's units fixed at the neighbouring slots), and test whether features 3.0.5 does not use
explain her choices better than any reweighting of the ones it does.

  collect VOICE_DIR OUT.pkl [--set train|test|all] [--env K=V ...]
      render the Donna texts with SPFY_HP_COMP_DUMP; keep, per gold slot, every scored candidate's cost breakdown
  fit TRAIN.pkl TEST.pkl VOICE_DIR [--miss 3]
      models: 3.0.5 as is (one temperature), per-component weights, finer splits, and probe features; reports the
      per-slot top-1 rate (Donna's unit is the cheapest given her neighbours) on train and held-out test"""
import pickle
import struct
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from scipy.optimize import minimize

import donna_census as DC

sys.path.insert(0, "/home/wags/Documents/Speechify/reveng/spfy4/tools/voicebuild")
import vb_vin as V  # noqa: E402

MAP = Path(DC.os.environ.get("S215_MAP", "/home/wags/ctmp/crysmara_rebuild_list/n6c_map.json"))


def stems_for(which):
    rows = DC.json.loads(DC.NA.ROWS.read_text())
    stems = sorted({r["stem"] for r in DC.json.loads(DC.SPLIT_ROWS.read_text())})
    keep = set(stems[1::2]) if which == "test" else set(stems[0::2]) if which == "train" else set(stems)
    by = DC.defaultdict(list)
    for r in rows:
        if r["stem"] in keep and DC.gold_rows(r):
            by[r["stem"]].append(r)
    return by


def collect_stem(vd, stem, rows, cmap, env):
    text = (DC.NA.DONNA / f"{stem}.txt").read_text(encoding="utf-8", errors="replace")
    words, slots = DC.render(vd, text, env)
    gold, word_start = DC.align(rows, words, slots)
    if gold is None:
        return []
    want = {s: cmap.get(str(r["unit"]), -1) for s, (r, _) in gold.items()}
    want = {s: (u if u is not None else -1) for s, u in want.items()}

    def nb(s, d):
        t = s + d
        if t < 0 or t >= len(slots):
            return None
        a, b = slots[s], slots[t]
        if a["phrase"] != b["phrase"] or abs(a["pslot"] - b["pslot"]) != 1:
            return None
        return t

    out = []
    for s in sorted(gold):
        w = want[s]
        sl = slots[s]
        if w < 0 or sl["anchor"]:
            continue
        cands = [(u, c) for u, c in sl["comps"].items() if c["total"] < DC.SENTINEL]
        if not cands:
            continue
        sl_l, sl_r = nb(s, -1), nb(s, 1)
        kind = "mid" if s % 2 == 0 else ("word" if s + 1 in word_start else "phone")
        out.append({
            "stem": stem, "slot": s, "want": w, "played": sl["played"], "offered": w in sl["cands"],
            "gl": want.get(sl_l, -1) if sl_l is not None else -2,
            "gr": want.get(sl_r, -1) if sl_r is not None else -2,
            "pl": slots[sl_l]["played"] if sl_l is not None else -2,
            "pr": slots[sl_r]["played"] if sl_r is not None else -2,
            "kind_r": kind, "phone": gold[s][0]["phone"], "half": gold[s][0]["half"],
            "uids": np.array([u for u, _ in cands], np.int64),
            "c": [c for _, c in cands],
        })
    return out


def collect():
    vd, out = Path(sys.argv[2]), Path(sys.argv[3])
    cmap = DC.json.loads(MAP.read_text(encoding="utf-8"))["map"]
    env = dict(e.split("=", 1) for i, e in enumerate(sys.argv) if i and sys.argv[i - 1] == "--env")
    by = stems_for(DC.arg("--set", "train"))
    with ThreadPoolExecutor(22) as ex:
        res = list(ex.map(lambda s: collect_stem(vd, s, by[s], cmap, env), sorted(by)))
    recs = [r for rr in res for r in rr]
    out.write_bytes(pickle.dumps({"voice": str(vd), "env": env, "recs": recs}))
    print(f"{len(by)} stems, {len(recs)} gold slots with scored candidates, "
          f"{sum(r['want'] in set(r['uids'].tolist()) for r in recs)} with Donna's unit scored -> {out}")


class Voice:
    def __init__(self, vd):
        vin = next(Path(vd).glob("*.vin"))
        r = V.Riff(V.read_encoded(vin))
        ver, data = V.unit_version(r)
        stride = V.UNIT_LAYOUT[ver]["size"]
        n = len(data) // stride
        raw = np.frombuffer(data, np.uint8, n * stride).reshape(n, stride)
        f = {name: (o, sz) for name, o, sz in V.UNIT_FIELDS[ver]}

        def col(name):
            o, sz = f[name]
            if sz == 1:
                return raw[:, o].astype(np.int64)
            return raw[:, o:o + 2].copy().view("<u2").ravel().astype(np.int64)
        self.n = n
        self.vin_path = vin
        self.prsl_raw = r.get(b"prsl")
        for k in ("file_idx", "local_pos", "dur_like", "f0_start", "f0_end", "f0_mid", "f0_context",
                  "flag_b", "context_cost", "phone_center", "is_first_half"):
            setattr(self, k, col(k))
        for k in ("sp_syl_in_phrase", "sp_syl_type", "sp_word_in_phrase", "sp_syl_in_word", "sp_phone_in_syl"):
            if k in f:
                setattr(self, k, col(k))
        self.curve, self.curve_max, self.curve_off = None, 0, 0
        hist = r.get(b"hist")
        if hist:
            hb = {t: b for t, b, _ in V.split_chunks(hist, 0, len(hist))}
            self.curve_max, self.curve_off = struct.unpack_from("<ii", hb[b"head"], 0)
            self.curve = np.frombuffer(hb[b"data"], "<f4").astype(np.float64)
        blob = r.get(b"hash")
        body = {t: b for t, b, _ in V.split_chunks(blob, 0, len(blob))}
        n_rows, n_cells = struct.unpack_from("<II", body[b"head"], 0)
        self.rows = np.frombuffer(body[b"rows"], "<u4", n_rows).astype(np.int64)
        self.cells_a = np.frombuffer(body[b"cell"], "<u4", n_cells, 0).astype(np.int64)
        self.cells_b = np.frombuffer(body[b"cell"], "<f4", n_cells, 4 * n_cells).astype(np.float64)
        self.n_cells = n_cells

    def miss_curve(self, prev, cur):
        """Engine F0-edge miss surcharge before F0_EDGE_CHANGE_WEIGHT, for GET_RID_OF_PATH_F0=1 voices: gated on
        the previous unit's f0_mid >= 21 and the current unit's f0_end > 20 (prev arrays x cur arrays, outer)."""
        if self.curve is None:
            return np.zeros((len(prev), len(cur)))
        pm = self.f0_mid[prev][:, None]
        ce = self.f0_end[cur][None, :]
        idx = np.clip(ce - int(self.curve_off) - pm, 0, int(self.curve_max) - 1)
        return np.where((pm >= 21) & (ce > 20), self.curve[idx], 0.0)

    def hash(self, left, right):
        """Vectorised lookup: (hit, cost) for pairs left -> right (cost nan on a miss)."""
        left, right = np.asarray(left), np.asarray(right)
        ok = (right >= 0) & (right < len(self.rows)) & (left >= 0)
        idx = np.where(ok, self.rows[np.clip(right, 0, len(self.rows) - 1)] + left, -1)
        ok &= (idx >= 0) & (idx < self.n_cells)
        ok[ok] &= self.cells_a[idx[ok]] == right[ok]
        cost = np.full(len(left), np.nan)
        cost[ok] = self.cells_b[idx[ok]]
        return ok, cost


def features(recs, vo, miss):
    """One row per candidate. Returns X (dict of named columns), seg starts, chosen index per slot, slot meta."""
    cols = DC.defaultdict(list)
    starts, chosen, meta = [], [], []
    k = 0
    for r in recs:
        uids = r["uids"]
        pos = np.flatnonzero(uids == r["want"])
        if len(pos) == 0 or r["gl"] < 0 or r["gr"] < 0:
            continue
        n = len(uids)
        starts.append(k)
        chosen.append(k + pos[0])
        meta.append(r)
        k += n
        c = r["c"]
        g = lambda key: np.array([x[key] for x in c], np.float64)  # noqa: E731
        for key in ("total", "sp", "flag", "ccos", "d", "f0", "dm", "dv", "fm", "fv", "vact"):
            cols[key].append(g(key))
        spk = np.array([x["spk"] for x in c], np.float64)
        cc = np.array([x["cc"] for x in c], np.float64)
        for i in range(5):
            cols[f"sp{i}"].append(spk[:, i])
        for i in range(4):
            cols[f"cc{i}"].append(cc[:, i])
        gl, gr = r["gl"], r["gr"]
        cont_l = (uids == gl + 1) & (vo.flag_b[uids] != 0)
        cont_r = np.full(n, gr) == uids + 1
        cont_r &= vo.flag_b[gr] != 0
        hit_l, cost_l = vo.hash(np.full(n, gl), uids)
        hit_r, cost_r = vo.hash(uids, np.full(n, gr))
        hit_l &= ~cont_l
        hit_r &= ~cont_r
        miss_l = ~cont_l & ~hit_l
        miss_r = ~cont_r & ~hit_r
        cols["cont_l"].append(cont_l.astype(float))
        cols["cont_r"].append(cont_r.astype(float))
        cols["hitc_l"].append(np.where(hit_l, cost_l, 0.0))
        cols["hitc_r"].append(np.where(hit_r, cost_r, 0.0))
        cols["hit_l"].append(hit_l.astype(float))
        cols["hit_r"].append(hit_r.astype(float))
        cols["miss_l"].append(miss_l.astype(float))
        cols["miss_r"].append(miss_r.astype(float))
        cols["join305"].append(np.where(hit_l, cost_l, 0.0) + np.where(hit_r, cost_r, 0.0)
                               + miss * (miss_l.astype(float) + miss_r.astype(float)))
        cols["same_file_l"].append(((vo.file_idx[uids] == vo.file_idx[gl]) & ~cont_l).astype(float))
        cols["same_file_r"].append(((vo.file_idx[uids] == vo.file_idx[gr]) & ~cont_r).astype(float))
        fe_l, fs = vo.f0_end[gl].astype(float), vo.f0_start[uids].astype(float)
        fe, fs_r = vo.f0_end[uids].astype(float), vo.f0_start[gr].astype(float)
        cols["pj_l"].append(np.where(~cont_l & (fe_l > 0) & (fs > 0), np.abs(fs - fe_l), 0.0))
        cols["pj_r"].append(np.where(~cont_r & (fe > 0) & (fs_r > 0), np.abs(fs_r - fe), 0.0))
        zd = np.where(g("dm") >= 0, (vo.f0_context[uids] - g("dm")) * g("dv"), 0.0)
        f0s = vo.f0_start[uids].astype(float)
        zf = np.where((g("fm") >= 0) & (g("vact") > 0) & (f0s > 0), (f0s - g("fm")) * g("fv"), 0.0)
        cols["zd"].append(zd)
        cols["zf"].append(zf)
        cols["zd_pos2"].append(np.maximum(zd, 0) ** 2)
        cols["zd_neg2"].append(np.minimum(zd, 0) ** 2)
        cols["zf_pos2"].append(np.maximum(zf, 0) ** 2)
        cols["zf_neg2"].append(np.minimum(zf, 0) ** 2)
        cols["zd_abs"].append(np.abs(zd))
        cols["zf_abs"].append(np.abs(zf))
        cols["f0miss"].append(((g("vact") > 0) & (g("fm") >= 0) & (f0s == 0)).astype(float))
        cols["dur_raw"].append(vo.dur_like[uids].astype(float))
        cols["f0_raw"].append(f0s)
    X = {key: np.concatenate(v) for key, v in cols.items()}
    return X, np.array(starts), np.array(chosen), meta


def seg_logsumexp(s, starts):
    m = np.maximum.reduceat(s, starts)
    rep = np.repeat(m, np.diff(np.append(starts, len(s))))
    return m + np.log(np.add.reduceat(np.exp(s - rep), starts)), rep


def fit_logit(A, starts, chosen, l2=1e-3, w0=None):
    """Minimise mean -log P(chosen) with P ∝ exp(-A·w)."""
    n_seg = len(starts)
    lens = np.diff(np.append(starts, A.shape[0]))

    def f(w):
        s = -(A @ w)
        lse, _ = seg_logsumexp(s, starts)
        p = np.exp(s - np.repeat(lse, lens))
        nll = (lse - s[chosen]).sum() / n_seg + l2 * (w @ w)
        ex = np.add.reduceat(p[:, None] * A, starts, axis=0)
        grad = (A[chosen] - ex).sum(0) / n_seg + 2 * l2 * w
        return nll, grad
    w0 = np.zeros(A.shape[1]) if w0 is None else w0
    res = minimize(f, w0, jac=True, method="L-BFGS-B", options={"maxiter": 2000})
    return res.x, res.fun


def top1(A, w, starts, chosen):
    s = A @ w
    mins = np.minimum.reduceat(s, starts)
    return float(np.mean(s[chosen] <= mins + 1e-9))


def design(X, names):
    return np.column_stack([X[n] for n in names])


MODELS = [
    ("3.0.5 as is (temperature only)", ["total", "join305"], "tied"),
    ("target only, 3.0.5 sum", ["total"], None),
    ("components + joins", ["sp", "flag", "ccos", "d", "f0", "cont_l", "cont_r", "hitc_l", "hitc_r", "miss_l",
                            "miss_r"], None),
    ("fine: sp0-4, cc0-3, flag, d, f0 + joins", ["sp0", "sp1", "sp2", "sp3", "sp4", "cc0", "cc1", "cc2", "cc3",
                                                 "flag", "d", "f0", "cont_l", "cont_r", "hitc_l", "hitc_r",
                                                 "miss_l", "miss_r"], None),
    ("fine + probes", ["sp0", "sp1", "sp2", "sp3", "sp4", "cc0", "cc1", "cc2", "cc3", "flag", "zd_pos2",
                       "zd_neg2", "zf_pos2", "zf_neg2", "zd_abs", "zf_abs", "f0miss", "cont_l", "cont_r",
                       "hitc_l", "hitc_r", "miss_l", "miss_r", "same_file_l", "same_file_r", "pj_l", "pj_r"], None),
]


def fit():
    tr = pickle.loads(Path(sys.argv[2]).read_bytes())
    te = pickle.loads(Path(sys.argv[3]).read_bytes())
    vo = Voice(sys.argv[4])
    miss = float(DC.arg("--miss", "3"))
    Xtr, str_, ctr, mtr = features(tr["recs"], vo, miss)
    Xte, ste, cte, mte = features(te["recs"], vo, miss)
    print(f"train slots {len(str_)} ({len(Xtr['total'])} cands), test slots {len(ste)} ({len(Xte['total'])} cands)")
    for name, X, st, ch, m in (("train", Xtr, str_, ctr, mtr), ("test", Xte, ste, cte, mte)):
        played = np.mean([r["played"] == r["want"] for r in m])
        print(f"  {name}: 3.0.5's full search plays Donna's unit on {played:.1%} of these slots")
    out = {}
    for title, names, mode in MODELS:
        Atr, Ate = design(Xtr, names), design(Xte, names)
        sd = Atr.std(0)
        sd[sd == 0] = 1.0
        if mode == "tied":
            a = Atr.sum(1, keepdims=True)
            w, nll = fit_logit(a, str_, ctr)
            wf = np.full(len(names), w[0])
        else:
            w, nll = fit_logit(Atr / sd, str_, ctr)
            wf = w / sd
        t_tr, t_te = top1(Atr, wf, str_, ctr), top1(Ate, wf, ste, cte)
        lse, _ = seg_logsumexp(-(Ate @ wf), ste)
        nll_te = float(np.mean(lse + (Ate @ wf)[cte]))
        print(f"\n== {title}\n   train nll {nll:.4f}  test nll {nll_te:.4f}  top-1 train {t_tr:.1%}  test {t_te:.1%}")
        for n_, v in zip(names, wf):
            print(f"   {n_:12} {v:10.4f}")
        out[title] = dict(zip(names, wf.tolist()))
    Path(DC.arg("--out", "/home/wags/ctmp/s215/rank_fit.json")).write_text(DC.json.dumps(out, indent=1))


if __name__ == "__main__":
    {"collect": collect, "fit": fit}[sys.argv[1]]()
