"""2.1.5 as a chain of two decisions, each learned from what it actually did (Tom, mtcuf dense gold), general
features only, no unit identities:
  STAY / LEAVE  at every slot where the recording being played could go on: does 2.1.5 stay on it?
  ENTRY         where it leaves: which unit does it start the next recording on?
A search then finds the most likely chain for unseen text: staying costs -log P(stay), changing recording costs
-log P(leave) (nothing when the recording cannot go on) plus -log P(entry unit). Scored on held-out clips per unit
and per whole word, next to stock 3.0.5 without pins.
  source tom_env.sh; python tom_chain.py [--train 300] [--dev 8] [--test 24] [--k 300] [--stay-rate 0.3] [--no-stock]"""
import json
import multiprocessing as mp
import os
import pickle
import sys
import time
import zlib
from pathlib import Path

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")

import lightgbm as lgb
import numpy as np

sys.path.insert(0, "/home/wags/Documents/Speechify/reveng/spfy4/tools/voicebuild")
import vb_vin as V  # noqa: E402

import fe_breaks as FB  # noqa: E402
from ccos_cmp import load  # noqa: E402
from ccos_file import runtime  # noqa: E402
from compat_sounds import K_ALT_DEFAULT, K_PROP_DEFAULT, build_compat  # noqa: E402
from prsl_audit import own_keys  # noqa: E402
from rank_fit import Voice  # noqa: E402
from tom_choice import ACOUSTIC, DENSE, FE, SP, SPLIT, VD, arg  # noqa: E402
from tom_decode import EDGE, TEXTS, fe_struct  # noqa: E402

EXT = 16
K_ALT = int(arg("--k-alt", K_ALT_DEFAULT))
K_PROP = int(arg("--k-prop", K_PROP_DEFAULT))
M_UNLISTED = int(arg("--m-unlisted", 8))
P_UNLISTED = int(arg("--p-unlisted", 12))
PT = {"n": 0}          # 1 inside worker processes: model predictions there must not start their own threads
_POOL_FN = None
_GRID_CTX = None


def _pool_call(i):
    return _POOL_FN(i)


def _grid_eval_dev(args):
    di, q = args
    dev, decode_fn, kw_fn = _GRID_CTX[:3]
    prep = dev[di]
    pk_ = decode_fn(prep, q["wE"], q["bL"], False, **kw_fn(q))
    return sum(pk_[k] == pz[3] for k, pz in enumerate(prep) if pz is not None and pz[3] >= 0)


def _grid_eval_test(args):
    ti, force, p = args
    _, decode_fn, kw_fn, test_flat = _GRID_CTX
    return decode_fn(test_flat[ti][2], p["wE"], p["bL"], force, **kw_fn(p))


def pmap(fn, n_items, procs):
    """fn(i) for i in range(n_items), in forked worker processes (they inherit everything fn closes over)."""
    global _POOL_FN
    if n_items == 0:
        return []
    if procs <= 1:
        return [fn(i) for i in range(n_items)]
    _POOL_FN = fn
    n_w = min(procs, n_items)
    cs = max(1, min(8, n_items // (n_w * 4)))
    with mp.get_context("fork").Pool(n_w) as p:
        return p.map(_pool_call, range(n_items), chunksize=cs)


def pred(model, X):
    return model.predict(X, raw_score=True, num_threads=PT["n"] or 12)


LAP = [time.time()]


def lap(name):
    now = time.time()
    print(f"      [{name}: {now - LAP[0]:.0f} s]", flush=True)
    LAP[0] = now
LA = 0 if "--no-look" in sys.argv else 40
STABLE = "--partition-shortlist" not in sys.argv
LCOLS = [2, 3, 6, 7]


# --rate R --bins B: learning rate and histogram bins of every model trained here (0.05 / 255 are the slow, original values)
# --fast: rate 0.15, 63 bins, half the features per tree. On the 300-clip landing rows (train_bench.py): 57 s instead of
# 157 s, 326 trees instead of 668, 2.1.5's unit first choice 88.1% against 87.6%
# --fast applies to the two landing models only: the stay/leave and per-unit models train in seconds either way, and a
# fast stay/leave model cost about 1.5 points of exact units end to end
TRAIN0 = {"learning_rate": float(arg("--rate", 0.05)), "max_bin": int(arg("--bins", 255))}
TRAIN = {"learning_rate": 0.15, "max_bin": 63, "feature_fraction": 0.5} if "--fast" in sys.argv else TRAIN0
LEAN_DROP = list(range(15, 23)) + list(range(28, 43))   # per-class pitch / duration, place in recording, acoustics
VARIANTS = {
    "binary (as used)": ({"objective": "binary", "num_leaves": 63, "min_data_in_leaf": 40, "feature_fraction": 0.8}, False),
    "binary, regularised": ({"objective": "binary", "num_leaves": 15, "min_data_in_leaf": 200, "feature_fraction": 0.5, "lambda_l2": 10.0}, False),
    "binary, lean features": ({"objective": "binary", "num_leaves": 63, "min_data_in_leaf": 40, "feature_fraction": 0.8}, True),
    "lambdarank": ({"objective": "lambdarank", "num_leaves": 63, "min_data_in_leaf": 40, "feature_fraction": 0.8}, False),
    "lambdarank, regularised": ({"objective": "lambdarank", "num_leaves": 15, "min_data_in_leaf": 200, "feature_fraction": 0.5, "lambda_l2": 10.0}, False),
    "lambdarank, lean features": ({"objective": "lambdarank", "num_leaves": 63, "min_data_in_leaf": 40, "feature_fraction": 0.8}, True),
    "listwise (xendcg)": ({"objective": "rank_xendcg", "num_leaves": 63, "min_data_in_leaf": 40, "feature_fraction": 0.8}, False),
    "listwise, regularised": ({"objective": "rank_xendcg", "num_leaves": 15, "min_data_in_leaf": 200, "feature_fraction": 0.5, "lambda_l2": 10.0}, False),
    "binary, 400 trees": ({"objective": "binary", "num_leaves": 63, "min_data_in_leaf": 40, "feature_fraction": 0.8, "_fixed": 400}, False),
    "lambdarank, top-1 metric": ({"objective": "lambdarank", "num_leaves": 63, "min_data_in_leaf": 40, "feature_fraction": 0.8,
                                 "lambdarank_truncation_level": 5, "eval_at": [1]}, False),
}


OTHER = [1.0, 1_000_000]   # weight of another voice's rows, first group number of theirs (set in main)


def init_of(name):
    """--init-from DIR: start a part from another voice's trained model (DIR/<name>.txt) and go on boosting on this
    voice's rows only: the other voice is the prior, this one corrects it. -> model path or None"""
    d = arg("--init-from", "")
    f = Path(d) / f"{name}.txt" if d else None
    if f is not None and f.exists():
        print(f"   {name}: continuing from {lgb.Booster(model_file=str(f)).current_iteration()} trees of {f}", flush=True)
        return str(f)
    return None


def train_entry(X, y, sizes, ge, variant, init=None):
    """-> (model, kept columns). Groups (one per recording change, 2.1.5's unit first) with ge % 10 == 0 are held out."""
    params, lean = VARIANTS[variant]
    cols = np.array([i for i in range(X.shape[1]) if not (lean and i in LEAN_DROP)])
    gv = np.asarray(ge) % 10 == 0
    rv = np.repeat(gv, sizes)
    lgb_th = int(arg("--lgb-threads", 22))
    P = dict(params, verbose=-1, num_threads=lgb_th, force_col_wise=True, **TRAIN)
    fixed = P.pop("_fixed", 0)
    rank = P["objective"] != "binary"
    allc = len(cols) == X.shape[1]
    # another voice's rows (--more-rows: group numbers from OTHER[1] up) weigh OTHER[0]; only this voice's held-out
    # groups decide when to stop
    other = np.asarray(ge) >= OTHER[1]
    wr = np.repeat(np.where(other, OTHER[0], 1.0), sizes) if other.any() and OTHER[0] != 1.0 else None
    tr = lgb.Dataset(X[~rv] if allc else X[~rv][:, cols], y[~rv], group=sizes[~gv] if rank else None, free_raw_data=init is None,
                     weight=None if wr is None else wr[~rv])
    if fixed:
        return lgb.train(P, tr, fixed), cols
    if other.any():
        gv = gv & ~other
        rv = np.repeat(gv, sizes)
    max_etrees = int(arg("--entry-trees", 450 if "--fast" in sys.argv else 1200))
    va = lgb.Dataset(X[rv] if allc else X[rv][:, cols], y[rv], group=sizes[gv] if rank else None, reference=tr)
    m = lgb.train(P, tr, max_etrees, valid_sets=[va], callbacks=[lgb.early_stopping(50, verbose=False)], init_model=init)
    if init:
        print(f"      now {m.current_iteration()} trees, best at {m.best_iteration}", flush=True)
    return m, cols


def entry_lab(X, y, sizes, ge):
    gv = np.asarray(ge) % 10 == 0
    rv = np.repeat(gv, sizes)
    ends = np.cumsum(sizes[gv])
    print(f"entry model variants, {int((~gv).sum())} recording changes to learn from, {int(gv.sum())} held out "
          f"(2.1.5's unit against about {int(np.median(sizes)) - 1} sampled others):")
    only = [v for v in arg("--variants", "").split(";") if v]
    for name in only or VARIANTS:
        m, cols = train_entry(X, y, sizes, ge, name)
        sc = m.predict(X[rv][:, cols], raw_score=True)
        r = np.array([int((sc[a:b] > sc[a]).sum()) for a, b in zip(np.r_[0, ends[:-1]], ends)])
        print(f"   {name:28} {m.best_iteration or m.num_trees():5} trees   first choice {100 * np.mean(r == 0):.1f}%   in first 3 {100 * np.mean(r < 3):.1f}%", flush=True)


def main():
    if arg("--lab-from", ""):
        d = np.load(arg("--lab-from", "") + "/entry_X.npz")
        entry_lab(d["X"], d["y"], d["sizes"], d["ge"])
        return
    n_train, n_dev, n_test, K = int(arg("--train", 300)), int(arg("--dev", 8)), int(arg("--test", 24)), int(arg("--k", 300))
    stay_rate = float(arg("--stay-rate", 0.3))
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
    id_of = {nm: i for i, nm in enumerate(labels) if nm}
    pau = id_of.get("pau", -1)
    _, half = own_keys(vo)
    cls = vo.phone_center * 2 + np.where(half >= 0, half, 1)
    compat, short_alt = build_compat(labels, cls)
    n_classes = compat.shape[0]
    by_class = {int(c): np.flatnonzero(cls == c) for c in np.unique(cls)}
    same_prev = np.r_[False, vo.file_idx[1:] == vo.file_idx[:-1]]
    cont = same_prev & (vo.flag_b != 0)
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
             (rlen - 1 - pos_in).astype(np.float32), rlen.astype(np.float32), cont.astype(np.float32)]
    ucols += [getattr(vo, k).astype(np.float32) for k in SP] + [zclass(ac[:, d]) for d in range(ac.shape[1])]
    U = np.stack(ucols, axis=1)
    sp = [np.clip(getattr(vo, k), 0, 15) for k in SP]
    # --lists: the voice's own candidate lists (as the engine uses them): members join the candidates, and membership
    # and position in the list for the slot's left-centre-right key become features
    LST = "--lists" in sys.argv
    # --targets DIR: the engine's own per-slot duration / pitch targets (slot_targets.py), and each candidate's distance
    # from them (pitch: (unit pitch byte - mean) * scale, exactly the engine's term; duration: two approximations)
    TG = arg("--targets", "")
    # --breaks: what the front end says about the phrase breaks around each phone (fe_breaks.py): 2.1.5 renders a word
    # differently before a "%" break than before a plain one, and fe_struct() cannot tell the two apart
    BRK = "--breaks" in sys.argv
    # --props DIR: learned 2.1.5 targets (target_probe.py). For each half-phone of the text the PROPERTIES of the unit
    # 2.1.5 would play are predicted (pitch at start / middle / end, voicing, length, spectral shape); each candidate is
    # then described by how far its own properties are from that prediction. Needs --breaks and --targets.
    PROPS = arg("--props", "")
    VOICED_F0 = ("--voiced-f0" in sys.argv) or (bool(PROPS) and (Path(PROPS) / "voiced_f0.flag").exists())
    CONTOUR_V3 = "--contour-v3" in sys.argv
    COHESIVE_V4 = "--cohesive-v4" in sys.argv
    carrier_u = np.zeros(n, np.uint8)
    if COHESIVE_V4:
        import struct as _st
        _vraw = V.read_encoded(next(VD.glob("*.vin")))
        _fb = b""
        _q = 12
        while _q + 8 <= len(_vraw):
            _fcc = _vraw[_q:_q + 4]
            _csz = _st.unpack_from("<I", _vraw, _q + 4)[0]
            if _fcc == b"feat":
                _fb = _vraw[_q + 8:_q + 8 + _csz]
                break
            _q += 8 + _csz + (_csz & 1)
        _p = 0
        _fn_map = {}
        while _p < len(_fb):
            _kl = _st.unpack_from("<H", _fb, _p)[0]
            _key = _fb[_p + 2:_p + 2 + _kl]
            _p += 2 + _kl
            _cnt = _st.unpack_from("<I", _fb, _p)[0]
            _p += 4
            for _ in range(_cnt):
                _nl = _st.unpack_from("<H", _fb, _p)[0]
                if _key == b"filename":
                    _fn_map[_st.unpack_from("<I", _fb, _p + 2 + _nl)[0]] = _fb[_p + 2:_p + 2 + _nl]
                _p += 2 + _nl + 4
        if any(v_.startswith((b"weather", b"news")) for v_ in _fn_map.values()):
            _fpen = np.zeros(max(_fn_map.keys(), default=0) + 1, np.uint8)
            for _fi, _nm in _fn_map.items():
                if _nm.startswith((b"weather", b"news", b"zz_")):
                    _fpen[_fi] = 0
                elif _nm.startswith((b"dip", b"letter")):
                    _fpen[_fi] = 2
                else:
                    _fpen[_fi] = 1
            carrier_u = _fpen[np.clip(vo.file_idx, 0, len(_fpen) - 1)]
    NPROP = 0
    if PROPS:
        st12 = lambda v_: np.where(v_ > 20, 12 * np.log2(np.maximum(v_, 1.0) / 100.0), 0.0)  # noqa: E731
        uprops = np.c_[st12(vo.f0_end.astype(float)), st12(vo.f0_start.astype(float)), st12(vo.f0_mid.astype(float)),
                       ((vo.f0_start > 0) | (vo.f0_mid > 20)).astype(float), np.log(np.maximum(vo.dur_like.astype(float), 1.0)), ac].astype(np.float32)
        if (Path(PROPS) / "unit_props.npy").exists():
            uprops = np.load(Path(PROPS) / "unit_props.npy")
        NPROP = uprops.shape[1]
    NPF = NPROP + 2 + 6 if PROPS else 0
    O_BRK = 14 + U.shape[1] + 6 + 3 + 1 + (4 if LST else 0) + (9 if TG else 0) + 2
    O_PROP = O_BRK + (FB.NB if BRK else 0)
    NF = O_PROP + NPF
    prop_of, propx_of = {}, {}
    prop_sd = np.ones(max(NPROP, 1), np.float32)
    tgt_of = {}
    brk_of = {}

    def with_breaks(st, path):
        if BRK and st:
            b = FB.breaks(path)
            brk_of[id(st)] = b if len(b) == len(st) else None
        return st
    ar_ = np.arange(n)
    part_ = np.where(half == 0, np.minimum(ar_ + 1, n - 1), np.maximum(ar_ - 1, 0))
    phone_dur = (vo.dur_like + np.where((half >= 0) & (vo.phone_center[part_] == vo.phone_center), vo.dur_like[part_], vo.dur_like)).astype(np.float32)
    list_of = {}
    if LST:
        from offer_probe import phone_names as feat_names
        from prsl_audit import groups
        fid = {nm: i for i, nm in feat_names(VD).items()}
        l2f = np.array([fid.get(nm, -1) for nm in labels])
        for kk, v in groups(next(VD.glob("*.vin"))).items():
            v = v[(v >= 0) & (v < n)]
            o = np.argsort(v, kind="stable")
            list_of[int(kk)] = (v[o], o.astype(np.float32), v)

    def list_key(c, tl):
        if tl[1] < 0 or tl[2] < 0:
            return None
        h = c & 1
        a, b_, r_ = l2f[tl[1]], l2f[c // 2], l2f[tl[2]]
        if a < 0 or b_ < 0 or r_ < 0:
            return None
        return list_of.get(int((a * 2 + h) * 10000 + (b_ * 2 + h) * 100 + r_ * 2 + h))
    rng = np.random.default_rng(1)
    stems = sorted(p.stem for p in DENSE.glob("*.json") if (FE / f"{p.stem}.fe").exists())
    stems = rng.permutation(stems).tolist()
    # --eval-at N: dev / test clips start at position N of the shuffled list instead of right after the training
    # clips, so models trained on different numbers of clips are scored on the SAME clips
    ev0 = int(arg("--eval-at", n_train))
    sets = {"train": stems[:n_train], "dev": stems[ev0:ev0 + n_dev], "test": stems[ev0 + n_dev:ev0 + n_dev + n_test]}

    # --extra "FE_DIR,DENSE_DIR,TARGET_DIR,MIN_CONF": more labelled clips (the off-air archive) added to the TRAINING set
    # only; dev and test stay the same clean clips whatever is added
    extra_src = {}
    if arg("--extra", ""):
        fe_x, dense_x, tg_x, conf_x = arg("--extra", "").split(",")
        for p in sorted(Path(dense_x).glob("*.json")):
            if (Path(fe_x) / f"{p.stem}.fe").exists() and p.stem not in set(stems):
                extra_src[p.stem] = (Path(fe_x), Path(dense_x), tg_x, float(conf_x))
        sets["train"] = sets["train"] + list(extra_src)
        print(f"{len(extra_src)} extra training clips from {dense_x} (labels with confidence >= {conf_x})", flush=True)

    # --weak-joins C: a recording change whose unit AFTER is confident but whose unit before is not (decodes are least
    # sure around joins; more than half of 2.1.5's changes in the clean clips are like this) still teaches the landing
    # model where 2.1.5 lands, as long as the decoder's own path has a join there by a margin of at least C. The unit
    # before is not trusted: no stay/leave row, no row for the landing model that looks at the previous unit.
    WEAK = float(arg("--weak-joins", -1))
    weak_of = {}
    alts_of = {}

    def _load_clip_raw(stem):
        fe_d, dense_d, tg_d, min_conf = extra_src.get(stem, (FE, DENSE, TG, 1.0))
        fe_p = fe_d / f"{stem}.fe"
        st = fe_struct(fe_p)
        d = json.loads((dense_d / f"{stem}.json").read_text())
        if len(st) != d["n_phones"]:
            return stem, None, [], None, None, None, None
        bk = FB.breaks(fe_p) if (BRK and st) else None
        if bk is not None and len(bk) != len(st):
            bk = None
        ta = None
        if TG and tg_d and (Path(tg_d) / f"{stem}.npy").exists():
            ta_ = np.load(Path(tg_d) / f"{stem}.npy")
            ta = ta_ if len(ta_) == 2 * len(st) else None
        clip_alts = bool(d.get("alts_decoded", False))
        slot_alts = set()
        wk_d = {}
        segs, cur = [], []
        for q in d["positions"]:
            s = 2 * q["p"] + q["h"]
            if clip_alts or q.get("alts"):
                slot_alts.add(s)
            g = q["unit"] if q["conf"] >= min_conf and 0 <= q["unit"] < n and (stem not in extra_src or q["conf"] < 50) else -1
            if g < 0 and 0 <= q["unit"] < n and q["conf"] < 50:
                wk_d[s] = (q["unit"], q["conf"])
            if cur and (s != cur[-1][0] + 1 or q["chunk"] != cur[-1][2]):
                segs.append(cur)
                cur = []
            cur.append((s, g, q["chunk"]))
        if cur:
            segs.append(cur)
        return stem, st, [s for s in segs if len(s) >= 2], bk, ta, wk_d, slot_alts

    def _register_clip(res):
        stem, st, segs, bk, ta, wk_d, slot_alts = res
        if st is not None:
            if BRK:
                brk_of[id(st)] = bk
            if TG:
                tgt_of[id(st)] = ta
            if wk_d:
                weak_of[id(st)] = wk_d
            if slot_alts:
                alts_of[id(st)] = slot_alts
        return stem, st, segs

    def clip(stem):
        _, st, segs = _register_clip(_load_clip_raw(stem))
        return st, segs

    slot_cache = {}

    def slot_classes(st):
        k = id(st)
        if k not in slot_cache:
            tc = np.array([id_of[nm] * 2 + h if nm in id_of else -1 for nm, _, _, _ in st for h in (0, 1)])
            slot_cache[k] = (tc, np.repeat([ph for _, _, ph, _ in st], 2))
        return slot_cache[k]

    def target(st, s):
        p, h = s // 2, s % 2
        name, cat, phrase, edge = st[p]
        c = id_of[name] * 2 + h if name in id_of else -1
        tl = [(id_of.get(st[q][0], -1) if 0 <= q < len(st) and st[q][2] == phrase else pau) for q in (p - 2, p - 1, p + 1, p + 2)]
        return c, tl, cat, (0 if h == 1 else edge)

    def extents(st, s, units):
        tc, phr = slot_classes(st)
        out = np.zeros((len(units), 2), np.float32)
        for side, d in ((0, -1), (1, 1)):
            alive = np.ones(len(units), bool)
            for i in range(1, EXT + 1):
                t = s + d * i
                if t < 0 or t >= len(tc) or phr[t] != phr[s] or tc[t] < 0 or tc[t] >= n_classes:
                    break
                uc = np.clip(units + d * i, 0, n - 1)
                ok = alive & (uc == units + d * i) & (compat[tc[t], cls[uc]] != 0) & (cont[np.clip(uc + 1, 0, n - 1)] if d < 0 else cont[uc])
                out[:, side] += ok
                alive = ok
                if not alive.any():
                    break
        return out

    def eff_neighbor(tk, cu):
        if tk < 0 or tk * 2 >= n_classes:
            return np.full(len(cu), tk, np.int64)
        ok_c = (cu >= 0) & (cu < nl) & (cu * 2 < n_classes)
        comp_c = ok_c & (compat[tk * 2, np.where(ok_c, cu * 2, 0)] != 0)
        return np.where(comp_c, cu, tk)

    def feats(c, tl, cat, edge, units, st, s):
        f = np.zeros((len(units), NF), np.float32)
        u_cls = cls[units]
        uhcc = (u_cls & 1) * nl + u_cls // 2
        eff_tl = [eff_neighbor(tl[k], ctx[units, k]) if tl[k] >= 0 else None for k in range(4)]
        for k in range(4):
            if tl[k] >= 0:
                cu = ctx[units, k]
                tk_arr = eff_tl[k]
                f[:, k] = np.where(cu < nl, T[uhcc, k, tk_arr, np.minimum(cu, nl - 1)], 0.0)
                f[:, 4 + k] = cu == tk_arr
        f[:, 8] = f[:, 1] + f[:, 2]
        f[:, 9] = f[:, 5] + f[:, 6]
        for fi in range(len(SP)):
            f[:, 10 + fi] = llr[fi, cat, sp[fi][units]]
        b = 14 + U.shape[1]
        f[:, 14:b] = U[units]
        f[:, b:b + 6] = [c, s % 2, cat % 12, (cat // 12) % 5, (cat // 60) % 4, cat // 240]
        e = extents(st, s, units)
        f[:, b + 6:b + 8] = e
        f[:, b + 8] = e.sum(1)
        f[:, b + 9] = edge
        if LST:
            f[:, b + 11] = -1.0
            f[:, b + 12] = 1.5
            if tl[1] >= 0 and tl[2] >= 0 and len(units):
                l1_a, r1_a = eff_tl[1], eff_tl[2]
                pkeys = (u_cls.astype(np.int64) << 32) | ((l1_a & 0xFFFF) << 16) | (r1_a & 0xFFFF)
                for pk in np.unique(pkeys):
                    uc_ = int(pk >> 32)
                    l1_ = int((pk >> 16) & 0xFFFF)
                    r1_ = int(pk & 0xFFFF)
                    if l1_ >= nl or r1_ >= nl:
                        continue
                    lk = list_key(uc_, (0, l1_, r1_, 0))
                    if lk is not None and len(lk[0]):
                        m_pk = pkeys == pk
                        u_sub = units[m_pk]
                        srt, rk, _ = lk
                        ix = np.minimum(np.searchsorted(srt, u_sub), len(srt) - 1)
                        inl = srt[ix] == u_sub
                        f[m_pk, b + 10] = inl
                        f[m_pk, b + 11] = np.where(inl, rk[ix], -1.0)
                        f[m_pk, b + 12] = np.where(inl, (rk[ix] + 0.5) / len(srt), 1.5)
                        f[m_pk, b + 13] = len(srt)
        if TG:
            tb = b + 10 + (4 if LST else 0)
            tg = tgt_of.get(id(st))
            if tg is not None and s < len(tg) and not np.isnan(tg[s, 0]):
                dm, dv, fm, fv = tg[s, :4]
                fb = vo.f0_start[units].astype(np.float32)
                zf = np.where(fb > 0, (fb - fm) * fv, 0.0)
                f[:, tb:tb + 9] = np.c_[np.ones(len(units)), np.full(len(units), dm), np.full(len(units), dv), np.full(len(units), fm),
                                        np.full(len(units), fv), zf, zf * zf, (phone_dur[units] - dm) * dv, (2 * vo.dur_like[units] - dm) * dv]
        v2b = b + 10 + (4 if LST else 0) + (9 if TG else 0)
        f[:, v2b] = (cls[units] == c).astype(np.float32)
        f[:, v2b + 1] = cls[units].astype(np.float32)
        if BRK:
            bk = brk_of.get(id(st))
            if bk is not None:
                f[:, O_BRK:O_BRK + FB.NB] = bk[s // 2]
        if PROPS:
            pv = prop_of.get(id(st))
            if pv is not None:
                z = (uprops[units] - pv[s]) / prop_sd
                if VOICED_F0 and NPROP >= 3:
                    z[:, :3] = np.where(uprops[units, :3] != 0.0, z[:, :3], np.float32(0.0))
                f[:, O_PROP:O_PROP + NPROP] = z
                f[:, O_PROP + NPROP] = (z[:, :5] ** 2).sum(1)
                f[:, O_PROP + NPROP + 1] = (z ** 2).sum(1)
                f[:, O_PROP + NPROP + 2:O_PROP + NPROP + 8] = propx_of[id(st)][s, 7:13]
        return f

    def _rank_class(cc, tl, lim):
        units = by_class[cc]
        if len(units) <= lim:
            return units
        hcc = (cc & 1) * nl + cc // 2
        cost = np.zeros(len(units), np.float32)
        for q in (1, 2):
            if tl[q] >= 0:
                cu = ctx[units, q]
                tq = eff_neighbor(tl[q], cu)
                cost += np.where(cu < nl, T[hcc, q, tq, np.minimum(cu, nl - 1)], 0.0)
        return units[np.argsort(cost, kind="stable")[:lim]] if STABLE else units[np.argpartition(cost, lim - 1)[:lim]]

    def shortlist(c, tl, k):
        top = _rank_class(c, tl, k)
        if LST and len(by_class[c]) > k:
            lk = list_key(c, tl)
            if lk is not None and len(lk[0]):
                top = np.union1d(top, lk[0][cls[lk[0]] == c])
        if K_ALT > 0 and 0 <= c < n_classes:
            parts = [top]
            for ca in short_alt[c]:
                if ca < 0:
                    break
                parts.append(_rank_class(int(ca), tl, K_ALT))
            if len(parts) > 1:
                top = np.unique(np.concatenate(parts))
        return top

    def can_stay(g, c):
        return g + 1 < n and cont[g + 1] and 0 <= c < n_classes and bool(compat[c, cls[g + 1]])

    from concurrent.futures import ThreadPoolExecutor
    loaded = {}
    with ThreadPoolExecutor(16) as _io_ex:
        for name, ss in sets.items():
            loaded[name] = [_register_clip(r_) for r_ in _io_ex.map(_load_clip_raw, ss)]
    # --predict DIR: no reference at all, just text. Every <stem>.fe in DIR becomes a "test" clip whose slots are all
    # unknown (one stretch per phrase); used with --export-shortlists to hand mtcuf candidates for new audio.
    PRED = arg("--predict", "")
    if PRED:
        items = []
        for f in sorted(Path(PRED).glob("*.fe")):
            st = with_breaks(fe_struct(f), f)
            if not st:
                continue
            tf_ = Path(arg("--predict-targets", "")) / f"{f.stem}.npy" if arg("--predict-targets", "") else None
            if TG and tf_ is not None and tf_.exists():
                ta = np.load(tf_)
                tgt_of[id(st)] = ta if len(ta) == 2 * len(st) else None
            segs, cur = [], []
            for p, (_, _, ph, _) in enumerate(st):
                for h in (0, 1):
                    if cur and cur[-1][2] != ph:
                        segs.append(cur)
                        cur = []
                    cur.append((2 * p + h, -1, ph))
            if cur:
                segs.append(cur)
            items.append((f.stem, st, [s for s in segs if len(s) >= 2]))
        loaded["dev"], loaded["test"] = [], items
        print(f"predict mode: {len(items)} texts from {PRED}", flush=True)
    if PROPS:
        if not (BRK and TG):
            sys.exit("--props needs --breaks and --targets")

        def prop_x(st):
            bk, tg = brk_of.get(id(st)), tgt_of.get(id(st))
            if bk is None or tg is None:
                return None
            m_ph = len(st)
            if not m_ph:
                return np.zeros((0, 13 + FB.NB + 4), np.float32)
            X = np.empty((2 * m_ph, 13 + FB.NB + 4), np.float32)
            c_arr = np.array([id_of.get(nm, -1) for nm, _, _, _ in st], np.int32)
            cat_arr = np.array([cat for _, cat, _, _ in st], np.int32)
            phr_arr = np.array([phr for _, _, phr, _ in st], np.int32)
            edg_arr = np.array([edg for _, _, _, edg in st], np.int32)
            idx_p = np.arange(m_ph)
            p_cols = np.empty((m_ph, 12 + FB.NB), np.float32)
            p_cols[:, 0] = c_arr
            p_cols[:, 1] = cat_arr % 12
            p_cols[:, 2] = (cat_arr // 12) % 5
            p_cols[:, 3] = (cat_arr // 60) % 4
            p_cols[:, 4] = cat_arr // 240
            p_cols[:, 5] = edg_arr
            for ci_, d_ in enumerate((-3, -2, -1, 1, 2, 3)):
                qk = idx_p + d_
                inb = (qk >= 0) & (qk < m_ph)
                qk_c = np.clip(qk, 0, m_ph - 1)
                p_cols[:, 6 + ci_] = np.where(inb & (phr_arr[qk_c] == phr_arr), c_arr[qk_c], -2)
            p_cols[:, 12:] = bk
            X[0::2, 0] = p_cols[:, 0]
            X[1::2, 0] = p_cols[:, 0]
            X[0::2, 1] = 0.0
            X[1::2, 1] = 1.0
            X[0::2, 2:13 + FB.NB] = p_cols[:, 1:]
            X[1::2, 2:13 + FB.NB] = p_cols[:, 1:]
            X[:, 13 + FB.NB:] = np.where(np.isnan(tg[:, :1]), -1.0, tg[:, :4])
            return X

        # Skip redundant prop predictions on clips this invocation never reads (--load skips train; --golden needs only
        # golden-clips test items; --reuse-prep with --no-diag already has all prepared features in prep.pkl)
        is_load = bool(arg("--load", ""))
        is_gold = bool(arg("--golden", ""))
        gold_lim = int(arg("--golden-clips", 3))
        reuse_only = ("--reuse-prep" in sys.argv and "--no-diag" in sys.argv and not is_gold
                      and (Path(arg("--save", "") or arg("--load", "")) / "prep.pkl").exists()
                      and (Path(PROPS) / "sd.npy").exists())
        groups = {"": [], "fold0_": [], "fold1_": []}
        pos_in_list = {s_: i_ for i_, s_ in enumerate(stems)}
        need_train = (not is_load) or ("--unit" in sys.argv and not (Path(arg("--load", "")) / "unit.txt").exists())
        need_dev = (not is_gold) or not (Path(PROPS) / "sd.npy").exists()
        if not reuse_only:
            for name, items in loaded.items():
                if name == "train" and not need_train:
                    continue
                if name == "dev" and not need_dev:
                    continue
                kept_g = 0
                for it in items:
                    if it[1]:
                        if is_gold and name == "test" and (not it[2] or kept_g >= gold_lim):
                            continue
                        kept_g += 1
                        xx = prop_x(it[1])
                        if xx is not None:
                            key = ""
                            if name == "train" and it[0] in extra_src and "--extra-insample" not in sys.argv:
                                # extra clips: group by base stem so x_<pin>_1..N never leak across fold0/fold1
                                import re as _re
                                bs_ = _re.sub(r"^x_(.*)_\d+$", r"\1", it[0])
                                key = f"fold{zlib.crc32(bs_.encode()) % 2}_"
                            elif name == "train" and it[0] not in extra_src and pos_in_list[it[0]] < SPLIT[0]:
                                key = f"fold{pos_in_list[it[0]] % 2}_"
                            groups[key].append((it[1], xx))
        from concurrent.futures import ThreadPoolExecutor
        _gw_f0 = json.loads(arg("--golden-weights", "{}")).get("f0Gain", 1.0)
        f0_gain = np.float32(float(arg("--f0-gain", _gw_f0)))
        if NPROP >= 3:
            _s64, _cnt64 = 0.0, 0
            for _v in uprops[:, 1].tolist():
                if _v != 0.0:
                    _s64 += _v
                    _cnt64 += 1
            f0_center = np.float32(_s64 / _cnt64) if _cnt64 else np.float32(0.0)
        else:
            f0_center = np.float32(0.0)

        def _smooth_f0_st(st_, ps):
            if not VOICED_F0 or NPROP < 3 or len(ps) == 0:
                return ps
            ps = ps.copy()
            ns = len(ps)
            sp_phr = np.repeat(np.array([x[2] for x in st_], np.int32), 2)
            b0 = ps[:, 0].astype(np.float32, copy=True)
            m0 = ps[:, 1].astype(np.float32, copy=True)
            e0 = ps[:, 2].astype(np.float32, copy=True)
            hp = np.zeros(ns, dtype=bool)
            hn = np.zeros(ns, dtype=bool)
            hp[1:] = sp_phr[:-1] == sp_phr[1:]
            hn[:-1] = sp_phr[:-1] == sp_phr[1:]
            e_prev = np.zeros_like(b0)
            e_prev[1:] = e0[:-1]
            b_next = np.zeros_like(b0)
            b_next[:-1] = b0[1:]
            ca = np.float32(0.125 if CONTOUR_V3 else 0.25)
            cb = np.float32(0.75 if CONTOUR_V3 else 0.5)
            ce_w = np.float32(0.875 if CONTOUR_V3 else 0.75)
            ps[:, 0] = np.where(hp, (ca * e_prev + cb * b0) + ca * m0, ce_w * b0 + ca * m0)
            ps[:, 1] = (ca * b0 + cb * m0) + ca * e0
            ps[:, 2] = np.where(hn, (ca * m0 + cb * e0) + ca * b_next, ca * m0 + ce_w * e0)
            if f0_gain != np.float32(1.0):
                piv = f0_center
                if CONTOUR_V3 and NPROP >= 4:
                    _usum, _ucnt = 0.0, 0
                    for _s in range(ns):
                        _v1 = float(ps[_s, 1])
                        if ps[_s, 3] >= np.float32(0.5) and _v1 != 0.0:
                            _usum += _v1
                            _ucnt += 1
                    if _ucnt:
                        piv = np.float32(_usum / _ucnt)
                gl = np.float32(1.0) + np.float32(0.5) * (f0_gain - np.float32(1.0)) if CONTOUR_V3 else f0_gain
                df0_p = ps[:, :3] - piv
                ps[:, :3] = piv + np.where(df0_p >= np.float32(0.0), f0_gain, gl) * df0_p
            return ps

        for key, lst in groups.items():
            if not lst:
                continue
            Xall = np.ascontiguousarray(np.concatenate([xx for _, xx in lst]))
            Pall = np.zeros((len(Xall), NPROP), np.float32)

            def _pred_prop(k_):
                Pall[:, k_] = lgb.Booster(model_file=f"{PROPS}/{key}prop{k_}.txt").predict(Xall, num_threads=2)

            with ThreadPoolExecutor(11) as ex_:
                list(ex_.map(_pred_prop, range(NPROP)))
            o_ = 0
            for st_, xx in lst:
                prop_of[id(st_)] = _smooth_f0_st(st_, Pall[o_:o_ + len(xx)])
                propx_of[id(st_)] = xx
                o_ += len(xx)
        # how wrong each predicted property typically is, on the dev clips (kept in the folder for runs with no dev clips)
        res_, u_dev_ = [], []
        for _, st, segs in loaded["dev"]:
            pv = prop_of.get(id(st)) if st else None
            if pv is None:
                continue
            for seg in segs:
                for s, g, _ in seg:
                    if g >= 0:
                        res_.append(uprops[g] - pv[s])
                        u_dev_.append(uprops[g])
        if len(res_) > 2000:
            res_arr = np.array(res_)
            prop_sd = np.maximum(np.sqrt(np.mean(res_arr ** 2, axis=0)), 1e-3).astype(np.float32)
            if VOICED_F0 and NPROP >= 3:
                udev_arr = np.array(u_dev_)
                for k_f0 in range(3):
                    mv_f0 = udev_arr[:, k_f0] != 0.0
                    if mv_f0.any():
                        prop_sd[k_f0] = np.float32(max(float(np.sqrt(np.mean(res_arr[mv_f0, k_f0] ** 2))), 1e-3))
            np.save(f"{PROPS}/sd.npy", prop_sd)
        else:
            prop_sd = np.load(f"{PROPS}/sd.npy")
        print(f"learned targets for {len(prop_of)} clips; typical error of the predicted pitch (semitones) {prop_sd[0]:.2f} / {prop_sd[1]:.2f} / {prop_sd[2]:.2f}, "
              f"length {prop_sd[4]:.3f}", flush=True)
        lap("learned targets predicted")
    # --extra-skip stay,entry,unit,llr: parts of the selector the extra clips do NOT train. The run labeller only labels
    # the insides of long runs (joins 1.7% of labelled neighbours against 8.8% in the clean clips, almost no runs of
    # 1-3 units), so the stay/leave model in particular would learn a world with a fifth of the joins.
    XSKIP = set(arg("--extra-skip", "").split(",")) - {""}
    DUMP = arg("--dump-rows", "")
    XROWS, XW = (arg("--more-rows", "").split(",") + ["1"])[:2] if arg("--more-rows", "") else ("", "1")
    XW, XOFF = float(XW), 1_000_000
    OTHER[0] = XW
    counts = np.ones((len(SP), 960, 16))
    for stem_, st, segs in loaded["train"]:
        if "llr" in XSKIP and stem_ in extra_src:
            continue
        for seg in segs:
            for s, g, _ in seg:
                if g >= 0:
                    for fi in range(len(SP)):
                        counts[fi, st[s // 2][1], sp[fi][g]] += 1
    marg = np.stack([np.bincount(x, minlength=16) + 1.0 for x in sp])
    llr = (np.log(counts / counts.sum(2, keepdims=True)) - np.log(marg / marg.sum(1, keepdims=True))[:, None, :]).astype(np.float32)

    LOAD, SAVE = arg("--load", ""), arg("--save", "")
    EV = arg("--entry", "binary (as used)")
    ecols = np.array([i for i in range(NF + (12 if LA else 0)) if not (VARIANTS[EV][1] and i in LEAN_DROP)])
    plays = np.zeros(n, np.int64)
    for _, st, segs in loaded["train"]:
        for seg in segs:
            for _, g, _ in seg:
                if g >= 0:
                    plays[g] += 1
    # diagnostic: restrict the candidates to units 2.1.5 is seen to play in clips outside dev / test
    #   --restrict unit   any unit it plays anywhere       --restrict key   units it plays for the same left-centre-right sounds
    RESTRICT = arg("--restrict", "")
    seen_any = np.zeros(n, bool)
    seen_key = {}
    if RESTRICT:
        held = set(sets["dev"]) | set(sets["test"])
        n_src = 0
        for stem in stems:
            if stem in held:
                continue
            st, segs = clip(stem)
            if not st:
                continue
            n_src += 1
            for seg in segs:
                for s, g, _ in seg:
                    if g >= 0:
                        seen_any[g] = True
                        c, tl, _, _ = target(st, s)
                        seen_key.setdefault((tl[1], c, tl[2]), set()).add(g)
        seen_key = {k: np.array(sorted(v)) for k, v in seen_key.items()}
        print(f"candidates restricted ({RESTRICT}) to units 2.1.5 plays in {n_src} other clips: {int(seen_any.sum())} units "
              f"({100 * seen_any.mean():.1f}% of the voice), {len(seen_key)} sound-in-context keys", flush=True)
    Xs, ys, ws, gs, Xe, ye, ge, jobs = [], [], [], [], [], [], [], []
    CACHE = arg("--cache", "")
    PROCS = int(arg("--procs", 20))
    BRIDGE = ("--no-bridge-seams" not in sys.argv) and (WEAK >= 0)
    import re as _re_gid
    clip_gid = [ci if stem_ not in extra_src else (10 * (ci + 1) + (zlib.crc32(_re_gid.sub(r"^x_(.*)_\d+$", r"\1", stem_).encode()) % 10))
                for ci, (stem_, _, _) in enumerate(loaded["train"])]
    if BRIDGE and not LOAD and not CACHE:
        # WSOLA cross-fades smear 1-3 half-phones right across recording changes, dropping conf < 1.0 on 57.7% of real
        # leaves while keeping ~100% of stays. Where two confident runs u0 (at i) and uj (at j, gap <= 6) are connected
        # by weak_of with at most ONE recording splice k_cut, every unit in (i..j) is uniquely pinned at both ends.
        n_br_same = n_br_cut = 0
        for stem_, st, segs in loaded["train"]:
            if not st or ("stay" in XSKIP and stem_ in extra_src):
                continue
            wk_map = weak_of.get(id(st))
            if not wk_map:
                continue
            tc_all, _ = slot_classes(st)
            for seg in segs:
                i_b = 0
                while i_b < len(seg):
                    if seg[i_b][1] >= 0 and i_b + 1 < len(seg) and seg[i_b + 1][1] < 0:
                        j_b = i_b + 1
                        while j_b < len(seg) and seg[j_b][1] < 0:
                            j_b += 1
                        if j_b < len(seg) and 1 <= (j_b - i_b - 1) <= 6:
                            u0, uj = seg[i_b][1], seg[j_b][1]
                            if uj == u0 + (j_b - i_b) and all(
                                u0 + d_ < n and cont[u0 + d_] and tc_all[seg[i_b + d_][0]] >= 0 and compat[tc_all[seg[i_b + d_][0]], cls[u0 + d_]]
                                for d_ in range(1, j_b - i_b + 1)
                            ):
                                for k_b in range(i_b + 1, j_b):
                                    seg[k_b] = (seg[k_b][0], u0 + (k_b - i_b), seg[k_b][2])
                                n_br_same += 1
                            elif uj != u0 + (j_b - i_b):
                                hit_cut = -1
                                for k_cut in range(i_b + 1, j_b + 1):
                                    ok_l = True
                                    for k_b in range(i_b + 1, k_cut):
                                        wu = wk_map.get(seg[k_b][0], (-1, 0.0))[0]
                                        tc_k = tc_all[seg[k_b][0]]
                                        if wu != u0 + (k_b - i_b) or not cont[wu] or tc_k < 0 or not compat[tc_k, cls[wu]]:
                                            ok_l = False
                                            break
                                    if not ok_l:
                                        continue
                                    ok_r = True
                                    for k_b in range(k_cut, j_b):
                                        wu = wk_map.get(seg[k_b][0], (-1, 0.0))[0]
                                        u_nxt = uj if k_b + 1 == j_b else wk_map.get(seg[k_b + 1][0], (-1, 0.0))[0]
                                        tc_k = tc_all[seg[k_b][0]]
                                        if wu != uj - (j_b - k_b) or wu < 0 or not cont[u_nxt] or tc_k < 0 or not compat[tc_k, cls[wu]]:
                                            ok_r = False
                                            break
                                    if ok_r:
                                        hit_cut = k_cut
                                        break
                                if hit_cut >= 0:
                                    for k_b in range(i_b + 1, hit_cut):
                                        seg[k_b] = (seg[k_b][0], u0 + (k_b - i_b), seg[k_b][2])
                                    for k_b in range(hit_cut, j_b):
                                        seg[k_b] = (seg[k_b][0], uj - (j_b - k_b), seg[k_b][2])
                                    n_br_cut += 1
                        i_b = j_b
                    else:
                        i_b += 1
        if n_br_cut or n_br_same:
            print(f"WSOLA seam bridges resolved on training clips: {n_br_cut} single-splice cuts, {n_br_same} unbroken runs", flush=True)

    def stay_clip(ci):
        PT["n"] = 1
        stem_, st, segs = loaded["train"][ci]
        no_stay, no_entry = (p_ in XSKIP and stem_ in extra_src for p_ in ("stay", "entry"))
        r = np.random.default_rng(7919 + ci)
        xs, y_, w_, jb = [], [], [], []
        tc_all, phr_all = slot_classes(st) if st else (None, None)
        wk_map = weak_of.get(id(st), {}) if st else {}
        alts_s = alts_of.get(id(st)) if st else None
        for si, seg in enumerate(segs if st else []):
            # Phrase-initial slot (or provably non-continuing chunk start): guaranteed landing row for entry_m (wp = -2)
            s0, g0, _ = seg[0]
            if g0 >= 0 and not no_entry:
                c0 = target(st, s0)[0]
                if c0 >= 0 and c0 in by_class and compat[c0, cls[g0]]:
                    if s0 == 0 or phr_all[s0] != phr_all[s0 - 1] or not cont[g0] or g0 == 0 or tc_all[s0 - 1] < 0 or not compat[tc_all[s0 - 1], cls[g0 - 1]]:
                        jb.append((si, 0, -2))
            # Recover exact leave slot across remaining short (1..6 hp) unlabelled WSOLA gaps where u0 provably left before uj
            if BRIDGE and not no_stay:
                i_g = 0
                while i_g < len(seg):
                    if seg[i_g][1] >= 0 and i_g + 1 < len(seg) and seg[i_g + 1][1] < 0:
                        j_g = i_g + 1
                        while j_g < len(seg) and seg[j_g][1] < 0:
                            j_g += 1
                        if j_g < len(seg) and 1 <= (j_g - i_g - 1) <= 6 and seg[j_g][1] != seg[i_g][1] + (j_g - i_g):
                            u0_g = seg[i_g][1]
                            d_l = 1
                            while i_g + d_l < j_g:
                                s_d = seg[i_g + d_l][0]
                                wu_d = wk_map.get(s_d, (-1, 0.0))[0]
                                c_d = tc_all[s_d]
                                if wu_d == u0_g + d_l and can_stay(u0_g + d_l - 1, c_d):
                                    d_l += 1
                                else:
                                    break
                            k_l = i_g + d_l
                            if k_l <= j_g:
                                gp_l = u0_g + d_l - 1
                                s_l = seg[k_l][0]
                                c_l, tl_l, cat_l, edge_l = target(st, s_l)
                                if c_l >= 0 and c_l in by_class and can_stay(gp_l, c_l) and (cls[gp_l + 1] == c_l or (alts_s is not None and s_l in alts_s)):
                                    xs.append(feats(c_l, tl_l, cat_l, edge_l, np.array([gp_l + 1]), st, s_l))
                                    y_.append(1)
                                    w_.append(1.0)
                        i_g = j_g
                    else:
                        i_g += 1
            for k in range(1, len(seg)):
                (s, g, _), (sp_, gp, _) = seg[k], seg[k - 1]
                if g >= 0 and gp < 0:
                    c = target(st, s)[0]
                    if c < 0 or c not in by_class or not compat[c, cls[g]] or no_entry:
                        continue
                    wk = wk_map.get(sp_) if WEAK >= 0 else None
                    if wk is not None and wk[1] >= WEAK and not (g == wk[0] + 1 and cont[g]):
                        jb.append((si, k, wk[0]))
                    elif not cont[g] or g == 0 or sp_ < 0 or tc_all[sp_] < 0 or not compat[tc_all[sp_], cls[g - 1]]:
                        # Mathematically impossible to have stayed from sp_ into g: guaranteed recording change
                        jb.append((si, k, -2))
                    continue
                if g < 0 or gp < 0:
                    continue
                c, tl, cat, edge = target(st, s)
                if c < 0 or c not in by_class or not compat[c, cls[g]]:
                    continue
                stayed = g == gp + 1 and cont[g]
                # Avoid cross-sound stay censoring bias on clips decoded without --alts
                stay_uncensored = stayed or cls[gp + 1] == c or (alts_s is not None and s in alts_s)
                if not no_stay and can_stay(gp, c) and stay_uncensored and (not stayed or r.random() < stay_rate):
                    xs.append(feats(c, tl, cat, edge, np.array([gp + 1]), st, s))
                    y_.append(int(not stayed))
                    w_.append(1.0 if not stayed else 1.0 / stay_rate)
                if not stayed and not no_entry:
                    jb.append((si, k, -1))
        return (np.concatenate(xs) if xs else np.zeros((0, NF), np.float32)), y_, w_, jb

    lap("setup, clips loaded")
    for ci, (x_, y_, w_, jb) in enumerate(pmap(stay_clip, 0 if LOAD or CACHE else len(loaded["train"]), PROCS)):
        Xs.append(x_)
        ys += y_
        ws += w_
        gs += [clip_gid[ci]] * len(y_)
        jobs += [(ci, loaded["train"][ci][1], loaded["train"][ci][2][si], k, wp) for si, k, wp in jb]
    P = {"objective": "binary", "num_leaves": 63, "min_data_in_leaf": 40, "feature_fraction": 0.8, "force_col_wise": True,
         "verbose": -1, "num_threads": int(arg("--lgb-threads", 22)), **TRAIN0}
    lap("stay/leave rows")
    if LOAD or CACHE:
        stay_m = lgb.Booster(model_file=f"{LOAD or CACHE}/stay.txt")
        print(f"stay/leave model loaded from {LOAD or CACHE}", flush=True)
    else:
        Xs, ys, ws, gs = np.concatenate(Xs), np.array(ys), np.array(ws), np.array(gs)
        # --dump-rows DIR: write every part's training rows (stay / landing / per-unit) and stop before training the
        # landing model. --more-rows DIR[,WEIGHT]: add another VOICE's dumped rows to this voice's before training
        # (2.1.5 is one engine: Tom's trained parts score 75.5% on Donna untouched). The other voice's clips keep
        # the one-in-ten held-out rule (their group numbers are shifted by a multiple of ten).
        if DUMP:
            Path(DUMP).mkdir(parents=True, exist_ok=True)
            np.savez(f"{DUMP}/stay.npz", X=Xs, y=ys, w=ws, g=gs)
        if XROWS:
            d_ = np.load(f"{XROWS}/stay.npz")
            assert d_["X"].shape[1] == Xs.shape[1], "the other voice's rows have a different layout"
            print(f"stay/leave rows: {len(ys)} of this voice + {len(d_['y'])} of the other (weight {XW:g})", flush=True)
            Xs, ys, ws, gs = np.r_[Xs, d_["X"]], np.r_[ys, d_["y"]], np.r_[ws, XW * d_["w"]], np.r_[gs, d_["g"] + XOFF]
        v = gs % 10 == 0
        tr_ = lgb.Dataset(Xs[~v], ys[~v], weight=ws[~v], free_raw_data=False)
        v = v & (gs < XOFF)
        P_stay = {**P, "learning_rate": float(arg("--stay-lr", P["learning_rate"]))}
        max_strees = int(arg("--stay-trees", 800 if "--fast" in sys.argv else 1500))
        stay_m = lgb.train(P_stay, tr_, max_strees, valid_sets=[lgb.Dataset(Xs[v], ys[v], weight=ws[v], reference=tr_)],
                           callbacks=[lgb.early_stopping(40, verbose=False)], init_model=init_of("stay"))
        del tr_
        pv = np.clip(stay_m.predict(Xs[v]), 1e-7, 1.0 - 1e-7)
        base = np.average(ys[v], weights=ws[v])
        ll = -np.average(ys[v] * np.log(pv) + (1 - ys[v]) * np.log(1 - pv), weights=ws[v])
        ll0 = -(base * np.log(base) + (1 - base) * np.log(1 - base))
        print(f"stay/leave model: {len(ys)} transitions where the recording could go on ({int(ys.sum())} leaves), {stay_m.best_iteration} "
              f"trees; held-out leave rate {100 * base:.1f}%, log-loss {ll:.3f} (knowing only the rate: {ll0:.3f})", flush=True)
        if SAVE:
            stay_m.save_model(f"{SAVE}/stay.txt", num_iteration=stay_m.best_iteration)
    imp = stay_m.feature_importance("gain")
    lap("stay/leave model")

    def lookahead(st, seg, k, units, F0):
        """The run each unit would start at seg[k] if 2.1.5 stayed wherever the stay/leave model says it stays:
        length, summed stay cost, right-context fit of the run's last unit, mean label fits and flag, why it stops
        (0 predicted leave, 1 recording cannot go on, 2 end of the stretch of text)."""
        m = len(units)
        L, cum, stop = np.ones(m, np.float32), np.zeros(m, np.float32), np.zeros(m, np.float32)
        last, acc = F0[:, LCOLS].copy(), F0[:, 10:15].copy()
        alive = np.arange(m)
        for i in range(1, LA + 1):
            c2 = -1
            if k + i < len(seg):
                s2 = seg[k + i][0]
                c2, tl2, cat2, e2 = target(st, s2)
            if c2 < 0 or c2 not in by_class:
                stop[alive] = 2
                alive = alive[:0]
                break
            u = units[alive] + i
            uc = np.minimum(u, n - 1)
            ok = (u < n) & (compat[c2, cls[uc]] != 0) & cont[uc]
            stop[alive[~ok]] = 1
            alive = alive[ok]
            if not len(alive):
                break
            F = feats(c2, tl2, cat2, e2, units[alive] + i, st, s2)
            z = pred(stay_m, F)
            keep = z < 0
            a2 = alive[keep]
            L[a2] += 1
            cum[a2] += np.logaddexp(0, z[keep])
            last[a2] = F[keep][:, LCOLS]
            acc[a2] += F[keep][:, 10:15]
            alive = a2
            if not len(alive):
                break
        stop[alive] = 2
        return np.c_[L, cum, last, acc / L[:, None], stop].astype(np.float32)

    acz = ((ac - ac.mean(0)) / (ac.std(0) + 1e-9)).astype(np.float32)
    PAIR = "--pair" in sys.argv
    JOIN = "--join" in sys.argv or PAIR

    # --join-net FILE: edge vectors learned from the join table (jc_net.py). With them the DLL's live-mode formula gives
    # a cost for ANY pair of units, not only the pairs the table lists, and feeds 4 spectral-edge features to pair_m.
    JN = arg("--join-net", "")
    if JN:
        jn_ = np.load(JN)
        JE = np.ascontiguousarray(jn_["end"], np.float32)
        JS = np.ascontiguousarray(jn_["start"], np.float32)
        jsc = jn_["scal"].astype(np.float64)
        j_scale, j_off = float(np.exp(jsc[0])), float(jsc[1])
        sp_ = np.logaddexp(0.0, jsc[2:6]).astype(np.float32)
        f0m_f, f0e_f = vo.f0_mid.astype(np.float32), vo.f0_end.astype(np.float32)
        v_unit = vo.f0_start > 0

    def net_parts_1d(lu, ru):
        lu = np.broadcast_to(np.asarray(lu, np.int64), ru.shape)
        l1, r1 = np.minimum(lu + 1, n - 1), np.maximum(ru - 1, 0)
        d_es = ((JE[lu] - JS[ru]) ** 2).sum(1)
        d_ee = ((JE[lu] - JE[r1]) ** 2).sum(1)
        d_ss = ((JS[l1] - JS[ru]) ** 2).sum(1)
        c1, c2 = cont[ru], cont[l1]
        d = (np.float32(2.0) * d_es + np.where(c1, d_ee, sp_[0])) + np.where(c2, d_ss, sp_[1])
        vl = v_unit[lu] & (vo.f0_mid[lu] > 20)
        vr = v_unit[ru] & (vo.f0_end[ru] > 20)
        df0 = np.where(vl & vr, np.abs(f0m_f[lu] - f0e_f[ru]) / np.float32(10.0), np.float32(0.0))
        vmis = (v_unit[lu] != v_unit[ru]).astype(np.float32)
        d = ((d + sp_[2] * df0) + sp_[3] * vmis).astype(np.float32)
        nc = (j_scale * d.astype(np.float64) + j_off).astype(np.float32)
        return (d_es.astype(np.float32),
                np.where(c1, d_ee, np.float32(-1.0)).astype(np.float32),
                np.where(c2, d_ss, np.float32(-1.0)).astype(np.float32),
                nc)

    _ci_jt = np.flatnonzero((vo.cells_a >= 0) & (vo.cells_a < n) & (vo.cells_b > 0.2) & (vo.cells_b < 900))
    _is_flat_jt = len(_ci_jt) == 0 or float(vo.cells_b[_ci_jt].std()) < 1e-4
    DROP_FLAT_JT = ("--drop-flat-jt" in sys.argv) and _is_flat_jt
    REPRICE_FLAT_JT = ("--reprice-flat-jt" in sys.argv) and _is_flat_jt and bool(JN)

    def joinf(gp, units):
        """How a candidate entry unit meets the unit played before it (gp, one unit or one per candidate): the
        candidate's own predecessor in its recording against gp (sound, pitch), pitch step across the join, same
        recording or not, whether the voice's join table lists the pair (with its table cost), and edge-net distances."""
        m = len(units)
        nj = acz.shape[1] + (13 if JN else 9)
        f = np.zeros((m, nj), np.float32)
        if JN:
            d_es, d_ee, d_ss, nc = net_parts_1d(gp, units)
        if DROP_FLAT_JT:
            hit_ok = np.zeros(m, bool)
            cost_ = np.full(m, -1.0, np.float32)
        else:
            hit_, cost_ = vo.hash(np.broadcast_to(gp, units.shape), units)
            hit_ok = hit_ & (cost_ > 0.2) & (cost_ < 900)
            if REPRICE_FLAT_JT:
                cost_ = np.maximum(nc, np.float32(0.25))
        f[:, acz.shape[1] + 7] = hit_ok
        f[:, acz.shape[1] + 8] = np.where(hit_ok, cost_, -1.0)
        pv = np.maximum(units - 1, 0)
        nat = cont[units] & (cls[pv] == cls[gp])
        f[:, :acz.shape[1]] = np.where(nat[:, None], np.abs(acz[pv] - acz[gp]), -1.0)
        b = acz.shape[1]
        f[:, b] = nat
        f[:, b + 1] = np.where(nat, f[:, :b].mean(1), -1.0)
        # Disk layout (viterbi.h): f0_end = onset (start), f0_mid = offset (end).
        v2 = (vo.f0_end[units] > 20) & (vo.f0_mid[gp] > 20)
        f[:, b + 2] = np.where(v2, vo.f0_end[units] - vo.f0_mid[gp], -99.0)
        v3 = nat & (vo.f0_mid[pv] > 20) & (vo.f0_mid[gp] > 20)
        f[:, b + 3] = np.where(v3, vo.f0_mid[pv] - vo.f0_mid[gp], -99.0)
        same = vo.file_idx[units] == vo.file_idx[gp]
        f[:, b + 4] = same
        f[:, b + 5] = np.where(same, np.clip(units - gp, -60, 60), 0)
        f[:, b + 6] = vo.dur_like[gp]
        if JN:
            f[:, b + 9] = d_es
            f[:, b + 10] = d_ee
            f[:, b + 11] = d_ss
            f[:, b + 12] = nc
        return f

    Xj = []
    by_clip = {}
    for ci, st, seg, k, wp in jobs:
        by_clip.setdefault(ci, []).append((st, seg, k, wp))
    clip_ids = sorted(by_clip)

    def entry_clip(j):
        PT["n"] = 1
        r = np.random.default_rng(104729 + clip_ids[j])
        max_hard = int(arg("--max-negs", 80))
        xe, y_, xj, strong = [], [], [], []
        for st, seg, k, wp in by_clip[clip_ids[j]]:
            s, g, _ = seg[k]
            gp = seg[k - 1][1] if k > 0 else -1
            # wp == -1: both g and gp confident; wp >= 0: weak predecessor wk[0]; wp == -2: no predecessor known
            is_strong = (wp == -1) and (gp >= 0)
            strong.append(is_strong)
            if wp >= 0:
                gp = wp
            elif wp == -2:
                gp = -9
            c, tl, cat, edge = target(st, s)
            hard = shortlist(c, tl, K)
            alts_s = alts_of.get(id(st))
            if cls[g] == c and (alts_s is None or s not in alts_s):
                hard = hard[cls[hard] == c]
            if arg("--negs", "40") == "all":
                if len(hard) > max_hard:
                    best40 = _rank_class(c, tl, min(40, max_hard // 2))
                    rem = np.setdiff1d(hard, best40, assume_unique=True)
                    take = min(max_hard - len(best40), len(rem))
                    hard_s = np.union1d(best40, r.choice(rem, take, replace=False)) if take > 0 else best40
                else:
                    hard_s = hard
                neg = np.unique(np.r_[hard_s, r.choice(by_class[c], min(16, len(by_class[c])), replace=False)])
            else:
                neg = np.r_[r.choice(hard, min(25, len(hard)), replace=False), r.choice(by_class[c], min(15, len(by_class[c])), replace=False)]
            neg = neg[neg != g]
            if gp >= 0:
                neg = neg[~(cont[neg] & (neg == gp + 1))]
            units = np.r_[g, neg]
            F0 = feats(c, tl, cat, edge, units, st, s)
            xe.append(np.c_[F0, lookahead(st, seg, k, units, F0)] if LA else F0)
            if JOIN and is_strong:
                xj.append(joinf(gp, units))
            y_.append(np.r_[1, np.zeros(len(neg), np.int8)])
        return np.concatenate(xe), y_, (np.concatenate(xj) if xj else None), strong

    gstrong = []
    for j, (x_, y_, xj_, sg_) in enumerate(pmap(entry_clip, len(clip_ids), PROCS)):
        Xe.append(x_)
        ye += y_
        ge += [clip_gid[clip_ids[j]]] * len(y_)
        gstrong += sg_
        if xj_ is not None:
            Xj.append(xj_)
    gstrong = np.array(gstrong, bool)
    if WEAK >= 0 and len(gstrong):
        print(f"recording changes to learn landings from: {int(gstrong.sum())} with both sides confident, {int((~gstrong).sum())} more with only "
              f"the unit after confident (join margin >= {WEAK:g})", flush=True)
    lap("landing rows")
    if LOAD:
        entry_m = lgb.Booster(model_file=f"{LOAD}/entry.txt")
    else:
        if CACHE:
            d = np.load(f"{CACHE}/entry_X.npz")
            Xa, ya, sizes, ge = d["X"], d["y"], d["sizes"], d["ge"]
        else:
            # Copy chunks into pre-allocated Xa while freeing Xe[idx] immediately so peak RAM stays 1x instead of 2x
            n_tot_rows = sum(len(x) for x in Xe)
            n_e_cols = Xe[0].shape[1]
            Xa = np.empty((n_tot_rows, n_e_cols), np.float32)
            pos_ = 0
            for idx_ in range(len(Xe)):
                m_ = len(Xe[idx_])
                Xa[pos_:pos_ + m_] = Xe[idx_]
                Xe[idx_] = None
                pos_ += m_
            Xe = None
            ya = np.concatenate(ye)
            sizes = np.array([len(x) for x in ye])
            ye = None
            if DUMP:
                np.savez(f"{DUMP}/entry.npz", X=Xa, y=ya, sizes=sizes, ge=np.array(ge), strong=gstrong,
                         Xj=np.concatenate(Xj) if Xj else np.zeros((0, 1), np.float32))
            if XROWS:
                d_ = np.load(f"{XROWS}/entry.npz")
                assert d_["X"].shape[1] == Xa.shape[1], "the other voice's landing rows have a different layout"
                print(f"landing rows: {len(sizes)} recording changes of this voice + {len(d_['sizes'])} of the other", flush=True)
                Xa, ya, sizes = np.r_[Xa, d_["X"]], np.r_[ya, d_["y"]], np.r_[sizes, d_["sizes"]]
                ge = list(ge) + (d_["ge"] + XOFF).tolist()
                gstrong = np.r_[gstrong, d_["strong"]]
                if len(d_["Xj"]):
                    Xj.append(d_["Xj"])
        va = np.repeat(np.array(ge) % 10 == 0, sizes)
        if SAVE and not CACHE:
            if len(Xa) < 12_000_000:
                np.savez(f"{SAVE}/entry_X.npz", X=Xa, y=ya, sizes=sizes, ge=np.array(ge))
        if "--entry-lab" in sys.argv:
            entry_lab(Xa, ya, sizes, ge)
            return
        entry_m, ecols = train_entry(Xa, ya, sizes, ge, EV, init_of("entry"))
        print(f"entry model ({EV}): {len(sizes)} recording changes, {len(Xa)} rows, {entry_m.best_iteration} trees", flush=True)
        if SAVE:
            entry_m.save_model(f"{SAVE}/entry.txt", num_iteration=entry_m.best_iteration)
    lap("landing model")
    entry_j = None
    if JOIN and LOAD and (Path(LOAD) / "pair.txt").exists():
        entry_j = lgb.Booster(model_file=f"{LOAD}/pair.txt")
    if JOIN and not LOAD:
        na_ = Xa.shape[1]
        if len(gstrong) == len(sizes) and not gstrong.all():
            # the model that looks at the previous unit learns only from changes whose previous unit is confident
            rs_ = np.repeat(gstrong, sizes)
            Xa, ya, sizes, ge = Xa[rs_], ya[rs_], sizes[gstrong], np.asarray(ge)[gstrong]
            del rs_
        nj_cols = Xj[0].shape[1]
        Xb = np.empty((len(Xa), na_ + nj_cols), np.float32)
        Xb[:, :na_] = Xa
        Xa = None
        pos_ = 0
        for idx_ in range(len(Xj)):
            m_ = len(Xj[idx_])
            Xb[pos_:pos_ + m_, na_:] = Xj[idx_]
            Xj[idx_] = None
            pos_ += m_
        Xj = None
        entry_j, _ = train_entry(Xb, ya, sizes, ge, EV.replace(", lean features", ""), init_of("pair"))
        if SAVE:
            entry_j.save_model(f"{SAVE}/pair.txt", num_iteration=entry_j.best_iteration)
        gvj = np.asarray(ge) % 10 == 0
        rvj = np.repeat(gvj, sizes)
        endsj = np.cumsum(sizes[gvj])
        for nm, mdl, XX in (("without join features", entry_m, Xb[rvj][:, :na_][:, ecols]), ("with join features", entry_j, Xb[rvj])):
            sc = mdl.predict(XX, raw_score=True)
            rk = np.array([int((sc[a:b] > sc[a]).sum()) for a, b in zip(np.r_[0, endsj[:-1]], endsj)])
            print(f"   held-out recording changes, entry model {nm}: first choice {100 * np.mean(rk == 0):.1f}%, in first 3 {100 * np.mean(rk < 3):.1f}%", flush=True)
        ij = entry_j.feature_importance("gain")
        jn = [f"join ac{d}" for d in range(acz.shape[1])] + ["join natural", "join ac mean", "f0 step", "f0 pred vs prev", "same rec", "uid step", "prev dur",
                                                             "pair listed in join table", "table cost"] + (["edge E-S", "edge E-Er1", "edge Sl1-S", "net join cost"] if JN else [])
        top = np.argsort(-ij)[:10]
        print(f"entry model with join features: {entry_j.best_iteration} trees; leans on: "
              + ", ".join(f"{jn[i - na_] if i >= na_ else i} {100 * ij[i] / ij.sum():.0f}%" for i in top), flush=True)
        del Xb
        lap("landing model with the previous unit")
    fn = (["ctx cost l2", "ctx cost l1", "ctx cost r1", "ctx cost r2", "l2 same", "l1 same", "r1 same", "r2 same", "ctx cost l1+r1",
           "l1+r1 same"] + [f"label fit {k}" for k in SP]
          + ["flag", "z f0 mid", "z f0 start", "z f0 end", "z dur", "voiced", "pos from start", "pos from end", "rec length", "continues"]
          + list(SP) + [f"ac{d}" for d in range(ac.shape[1])]
          + ["class", "half", "stress/accent", "syl in phrase", "word in phrase", "syl in word", "extent left", "extent right", "extent sum", "edge"]
          + (["in the vendor list", "position in the vendor list", "relative position in the list", "vendor list size"] if LST else [])
          + (["has targets", "target dur mean", "target dur scale", "target pitch mean", "target pitch scale", "pitch vs target", "pitch vs target squared",
              "phone dur vs target", "unit dur vs target"] if TG else [])
          + ["same sound", "unit class"]
          + (FB.NAMES if BRK else [])
          + ((["vs learned target: " + nm_ for nm_ in ["pitch start", "pitch middle", "pitch end", "voiced", "length"] + [f"spectral {i_}" for i_ in range(NPROP - 5)]]
              + ["distance to learned pitch + length", "distance to all learned targets"] + [f"sound at {k_:+d}" for k_ in (-3, -2, -1, 1, 2, 3)]) if PROPS else [])
          + ["run length", "run stay cost", "run end ctx cost r1", "run end ctx cost r2", "run end r1 same", "run end r2 same"]
          + [f"run mean label fit {k}" for k in SP] + ["run mean flag", "run stop reason"])
    for name, im, cl in (("stay/leave", imp, np.arange(NF)), ("entry", entry_m.feature_importance("gain"), ecols)):
        top = np.argsort(-im)[:8]
        print(f"   {name} model leans on: " + ", ".join(f"{fn[cl[i]] if cl[i] < len(fn) else cl[i]} {100 * im[i] / im.sum():.0f}%" for i in top))
    Xs = Xa = Xe = None

    # optional per-unit evidence along the whole path: "is this the unit 2.1.5 plays in this slot", any position in a run
    # the voice's own join table, indexed by the right-hand unit: listed left partners and the table cost
    JT = "--jt" in sys.argv
    if DROP_FLAT_JT:
        jt_left, jt_cost, jt_ptr = np.zeros(0, np.int64), np.zeros(0, np.float32), np.zeros(n + 1, np.int64)
        print("join table: flat dummy hash detected (--drop-flat-jt) -> routing all joins through jc_net + pair_m", flush=True)
    else:
        ci = _ci_jt
        jr = vo.cells_a[ci]
        jlft = ci - vo.rows[jr]
        okj = (jlft >= 0) & (jlft < n)
        oj = np.argsort(jr[okj], kind="stable")
        jt_left = jlft[okj][oj]
        jr_sorted = jr[okj][oj]
        if REPRICE_FLAT_JT:
            jt_cost = np.empty(len(jt_left), np.float32)
            for a_j in range(0, len(jt_left), 500_000):
                b_j = min(len(jt_left), a_j + 500_000)
                jt_cost[a_j:b_j] = np.maximum(net_parts_1d(jt_left[a_j:b_j], jr_sorted[a_j:b_j])[3], np.float32(0.25))
            print(f"join table: repriced {len(jt_left)} flat dummy pairs with jc_net (median {float(np.median(jt_cost)):.2f}, p90 {float(np.percentile(jt_cost, 90)):.2f})", flush=True)
        else:
            jt_cost = vo.cells_b[ci][okj][oj].astype(np.float32)
            print(f"join table: {len(jt_left)} listed pairs with a real cost", flush=True)
        jt_ptr = np.searchsorted(jr_sorted, np.arange(n + 1))
    unit_m = None
    if "--unit" in sys.argv:
        up = f"{LOAD}/unit.txt" if LOAD else ""
        if up and Path(up).exists():
            unit_m = lgb.Booster(model_file=up)
        else:
            def unit_clip(ci):
                PT["n"] = 1
                stem_, st, segs = loaded["train"][ci]
                if "unit" in XSKIP and stem_ in extra_src:
                    return None, []
                r_ = np.random.default_rng(15485863 + ci)
                xu, yu_ = [], []
                slots = [(seg, k) for seg in segs for k in range(len(seg)) if seg[k][1] >= 0] if st else []
                cap_u = int(arg("--extra-unit-cap", 24)) if stem_ in extra_src else int(arg("--per-clip", 200))
                for i in r_.permutation(len(slots))[:cap_u]:
                    seg, k = slots[i]
                    s, g, _ = seg[k]
                    c, tl, cat, edge = target(st, s)
                    if c < 0 or c not in by_class or not compat[c, cls[g]]:
                        continue
                    hard = shortlist(c, tl, K)
                    alts_s = alts_of.get(id(st))
                    if cls[g] == c and (alts_s is None or s not in alts_s):
                        hard = hard[cls[hard] == c]
                    neg = np.r_[r_.choice(hard, min(25, len(hard)), replace=False), r_.choice(by_class[c], min(15, len(by_class[c])), replace=False)]
                    neg = neg[neg != g]
                    xu.append(feats(c, tl, cat, edge, np.r_[g, neg], st, s))
                    yu_.append(np.r_[1, np.zeros(len(neg), np.int8)])
                return (np.concatenate(xu) if xu else None), yu_

            Xu_chunks, yu, gu = [], [], []
            for ci, (xu_c, yu_) in enumerate(pmap(unit_clip, len(loaded["train"]), PROCS)):
                if xu_c is not None:
                    Xu_chunks.append(xu_c)
                    yu += yu_
                    gu += [clip_gid[ci]] * len(yu_)
            su = np.array([len(x) for x in yu])
            vu = np.repeat(np.array(gu) % 10 == 0, su)
            n_u_rows = sum(len(x) for x in Xu_chunks)
            Xu = np.empty((n_u_rows, NF), np.float32)
            pos_u = 0
            for idx_u in range(len(Xu_chunks)):
                m_u = len(Xu_chunks[idx_u])
                Xu[pos_u:pos_u + m_u] = Xu_chunks[idx_u]
                Xu_chunks[idx_u] = None
                pos_u += m_u
            Xu_chunks = None
            yu = np.concatenate(yu)
            if DUMP:
                np.savez(f"{DUMP}/unit.npz", X=Xu, y=yu, sizes=su, g=np.array(gu))
                print(f"training rows of all parts written to {DUMP}", flush=True)
                return
            if XROWS:
                d_ = np.load(f"{XROWS}/unit.npz")
                assert d_["X"].shape[1] == Xu.shape[1], "the other voice's per-unit rows have a different layout"
                print(f"per-unit rows: {len(gu)} slots of this voice + {len(d_['g'])} of the other", flush=True)
                Xu, yu = np.r_[Xu, d_["X"]], np.r_[yu, d_["y"]]
                wu = np.r_[np.ones(len(vu)), np.full(int(d_["sizes"].sum()), XW)]
                vo_ = np.r_[vu, np.zeros(int(d_["sizes"].sum()), bool)]
                vu = np.r_[vu, np.repeat((d_["g"] + XOFF) % 10 == 0, d_["sizes"])]
                gu = list(gu) + (d_["g"] + XOFF).tolist()
                max_utrees = int(arg("--unit-trees", 400 if "--fast" in sys.argv else 1500))
                tr_ = lgb.Dataset(Xu[~vu], yu[~vu], weight=wu[~vu], free_raw_data=False)
                unit_m = lgb.train(P, tr_, max_utrees, valid_sets=[lgb.Dataset(Xu[vo_], yu[vo_], reference=tr_)],
                                   callbacks=[lgb.early_stopping(50, verbose=False)])
                del tr_
            else:
                max_utrees = int(arg("--unit-trees", 400 if "--fast" in sys.argv else 1500))
                tr_ = lgb.Dataset(Xu[~vu], yu[~vu], free_raw_data=False)
                unit_m = lgb.train(P, tr_, max_utrees, valid_sets=[lgb.Dataset(Xu[vu], yu[vu], reference=tr_)],
                                   callbacks=[lgb.early_stopping(50, verbose=False)], init_model=init_of("unit"))
                del tr_
            print(f"unit model: {len(gu)} slots, {len(Xu)} rows, {unit_m.best_iteration} trees", flush=True)
            if SAVE or LOAD:
                unit_m.save_model(f"{SAVE or LOAD}/unit.txt", num_iteration=unit_m.best_iteration)
            del Xu
            lap("per-unit model")

    # shortlist export needs the landing scores only: no pair model, no per-unit model
    LIGHT = bool(arg("--export-shortlists", ""))
    PAIR_KEEP = float(arg("--pair-keep", 0))

    GOLD = {"on": None}

    def prepare(st, seg):
        # 1. Per-slot shortlists + top-K_PROP compatible units nearest to learned target pv[s]
        slot_meta = []
        cands = []
        pv_st = prop_of.get(id(st)) if PROPS else None
        for s, g, _ in seg:
            c, tl, cat, edge = target(st, s)
            if c < 0 or c not in by_class:
                slot_meta.append(None)
                cands.append(None)
                continue
            slot_meta.append((c, tl, cat, edge, g, s))
            sc_ = shortlist(c, tl, K)
            if pv_st is not None and K_PROP > 0 and 0 <= c < n_classes:
                cu_all = np.flatnonzero(compat[c, cls] != 0)
                if len(cu_all) <= K_PROP:
                    near_u = cu_all
                else:
                    z_p = (uprops[cu_all] - pv_st[s]) / prop_sd
                    if VOICED_F0 and NPROP >= 3:
                        z_p[:, :3] = np.where(uprops[cu_all, :3] != 0.0, z_p[:, :3], np.float32(0.0))
                    d_prop = (z_p * z_p).sum(1)
                    near_u = cu_all[np.argsort(d_prop, kind="stable")[:K_PROP]]
                sc_ = np.union1d(sc_, near_u)
            cands.append(np.sort(sc_))
        # 2. Left-to-right continuation pass (prev + 1)
        for k in range(1, len(cands)):
            if cands[k] is not None and cands[k - 1] is not None:
                c = slot_meta[k][0]
                nx = cands[k - 1] + 1
                nx = nx[nx < n]
                nx = nx[(compat[c, cls[nx]] != 0) & cont[nx]]
                if len(nx):
                    cands[k] = np.union1d(cands[k], nx)
        # 3. Right-to-left continuation pass (next - 1): pulls run starts into cand[k]
        for k in range(len(cands) - 2, -1, -1):
            if cands[k] is not None and cands[k + 1] is not None:
                c = slot_meta[k][0]
                nx = cands[k + 1]
                nx = nx[(nx > 0) & cont[nx]]
                pv = nx - 1
                pv = pv[compat[c, cls[pv]] != 0]
                if len(pv):
                    cands[k] = np.union1d(cands[k], pv)
        # 4. Build per-slot feature matrices, then evaluate stay_m and unit_m in ONE batched call per stretch
        #    (60x fewer Booster.predict calls, L2-cache friendly, 0-ULP identical to per-slot predict)
        valid_ks = []
        F_list = [None] * len(slot_meta)
        for k, meta in enumerate(slot_meta):
            if meta is None:
                continue
            c, tl, cat, edge, g, s = meta
            cand = cands[k]
            if RESTRICT == "unit":
                keep = cand[seen_any[cand]]
                cand = keep if len(keep) else cand
            elif RESTRICT == "key":
                allow = seen_key.get((tl[1], c, tl[2]))
                if allow is not None:
                    allow = allow[compat[c, cls[allow]] != 0]
                    cand = np.union1d(allow, cand[seen_any[cand] & np.isin(cand, allow)]) if len(allow) else cand
                else:
                    keep = cand[seen_any[cand]]
                    cand = keep if len(keep) else cand
            cands[k] = cand
            F_list[k] = feats(c, tl, cat, edge, cand, st, s)
            valid_ks.append(k)
        rows = [None] * len(slot_meta)
        pre_uc = [None] * len(slot_meta)
        pre_leave = [None] * len(slot_meta)
        if valid_ks:
            lens = [len(cands[k]) for k in valid_ks]
            offs = np.r_[0, np.cumsum(lens)]
            F_cat = np.concatenate([F_list[k] for k in valid_ks], axis=0)
            z_cat = pred(stay_m, F_cat)
            uc_cat = (-pred(unit_m, F_cat)).astype(np.float32) if unit_m is not None and not LIGHT else None
            for idx_k, k in enumerate(valid_ks):
                c, tl, cat, edge, g, s = slot_meta[k]
                a_, b_ = int(offs[idx_k]), int(offs[idx_k + 1])
                zk_s = z_cat[a_:b_]
                rows[k] = (cands[k], F_list[k], zk_s, edge, g, s, c)
                pre_uc[k] = uc_cat[a_:b_] if uc_cat is not None else np.zeros(b_ - a_, np.float32)
                pre_leave[k] = np.logaddexp(0, -zk_s).astype(np.float32)
        # the same look-ahead as lookahead(), built right to left from the per-slot arrays
        look, nxt = [None] * len(rows), None
        for k in range(len(rows) - 1, -1, -1):
            if rows[k] is None:
                nxt = None
                continue
            cand, F, z = rows[k][:3]
            m = len(cand)
            L, cum, stop = np.ones(m, np.float32), np.zeros(m, np.float32), np.full(m, 2.0, np.float32)
            last, acc = F[:, LCOLS].copy(), F[:, 10:15].copy()
            if nxt is not None and LA:
                c2, z2, L2, cum2, last2, acc2, stop2 = nxt
                ix = np.minimum(np.searchsorted(c2, cand + 1), len(c2) - 1)
                pres = (c2[ix] == cand + 1) & cont[np.minimum(cand + 1, n - 1)]
                stop[:] = 1
                stays = pres & (z2[ix] < 0)
                stop[pres & ~stays] = 0
                j = ix[stays]
                L[stays] = 1 + L2[j]
                cum[stays] = np.logaddexp(0, z2[j]) + cum2[j]
                last[stays] = last2[j]
                acc[stays] += acc2[j]
                stop[stays] = stop2[j]
            nxt = (cand, z, L, cum, last, acc, stop)
            look[k] = np.c_[np.minimum(L, LA + 1), cum, last, acc / L[:, None], stop].astype(np.float32)
        # Batch entry_m across the entire stretch
        Fe_list = [None] * len(rows)
        e_list = [None] * len(rows)
        zk_list = [0.0] * len(rows)
        if valid_ks:
            for k in valid_ks:
                Fe_list[k] = np.c_[rows[k][1], look[k]] if LA else rows[k][1]
            Fe_cat = np.concatenate([Fe_list[k][:, ecols] for k in valid_ks], axis=0)
            eraw_cat = pred(entry_m, Fe_cat)
            for idx_k, k in enumerate(valid_ks):
                a_, b_ = int(offs[idx_k]), int(offs[idx_k + 1])
                er = eraw_cat[a_:b_]
                zk = float(np.logaddexp.reduce(er))
                zk_list[k] = zk
                e_list[k] = (zk - er).astype(np.float32)
        # Build pair lists per slot, then batch entry_j across the entire stretch
        pair_meta = [None] * len(rows)
        fj_chunks = []
        fj_slots = []
        for k, rw in enumerate(rows):
            if rw is None:
                continue
            cand = rw[0]
            e = e_list[k]
            if k and rows[k - 1] is not None and not LIGHT:
                pc = rows[k - 1][0]
                keep_thr = float(e.min() + PAIR_KEEP) if PAIR_KEEP > 0 else np.inf
                cnt = jt_ptr[cand + 1] - jt_ptr[cand]
                tot = int(cnt.sum())
                if tot:
                    flat = np.repeat(jt_ptr[cand] - np.r_[0, np.cumsum(cnt)[:-1]], cnt) + np.arange(tot)
                    vi = np.repeat(np.arange(len(cand), dtype=np.int32), cnt)
                    lf = jt_left[flat]
                    pos = np.minimum(np.searchsorted(pc, lf), len(pc) - 1).astype(np.int32)
                    ok = pc[pos] == lf
                    vi, pos, jc2 = vi[ok], pos[ok], jt_cost[flat][ok]
                else:
                    vi, pos, jc2 = np.zeros(0, np.int32), np.zeros(0, np.int32), np.zeros(0, np.float32)
                if entry_j is not None and M_UNLISTED > 0 and P_UNLISTED > 0 and len(pc) and len(cand):
                    pscore = pre_uc[k - 1] + pre_leave[k - 1]
                    top_prev = np.sort(np.argsort(pscore, kind="stable")[:min(P_UNLISTED, len(pc))]).astype(np.int32)
                    top_cur = np.argsort(e, kind="stable")[:min(M_UNLISTED, len(cand))]
                    top_cur = np.sort(top_cur[e[top_cur] <= keep_thr]).astype(np.int32)
                    if len(top_cur) and len(top_prev):
                        listed_set = set(zip(vi.tolist(), pos.tolist()))
                        uvi, upos = [], []
                        for ci_ in top_cur.tolist():
                            u_cur = int(cand[ci_])
                            is_c = bool(cont[u_cur])
                            for pi_ in top_prev.tolist():
                                if (is_c and int(pc[pi_]) + 1 == u_cur) or (ci_, pi_) in listed_set:
                                    continue
                                uvi.append(ci_)
                                upos.append(pi_)
                        if uvi:
                            uvi_a = np.array(uvi, np.int32)
                            upos_a = np.array(upos, np.int32)
                            ucost_a = np.full(len(uvi_a), -1.0, np.float32)
                            all_vi = np.r_[vi, uvi_a]
                            all_pos = np.r_[pos, upos_a]
                            all_cost = np.r_[jc2, ucost_a]
                            ord_ = np.argsort(all_vi, kind="stable")
                            vi, pos, jc2 = all_vi[ord_], all_pos[ord_], all_cost[ord_]
                if len(vi):
                    pe = e[vi].copy()
                    sel = None
                    if entry_j is not None:
                        sel = np.flatnonzero(e[vi] <= keep_thr) if PAIR_KEEP > 0 else np.arange(len(vi))
                        if len(sel):
                            jf = joinf(pc[pos[sel]], cand[vi[sel]])
                            b_ = acz.shape[1]
                            jf[:, b_ + 7] = (jc2[sel] >= 0.0).astype(np.float32)
                            jf[:, b_ + 8] = jc2[sel]
                            fj_chunks.append(np.c_[Fe_list[k][vi[sel]], jf])
                            fj_slots.append((k, sel))
                    pair_meta[k] = [vi, pos, jc2, pe]
        if fj_chunks:
            pj_cat = pred(entry_j, np.concatenate(fj_chunks, axis=0))
            po_ = 0
            for k, sel in fj_slots:
                m_s = len(sel)
                pair_meta[k][3][sel] = (zk_list[k] - pj_cat[po_:po_ + m_s]).astype(np.float32)
                po_ += m_s
        out = []
        for k, rw in enumerate(rows):
            if rw is None:
                out.append(None)
                continue
            cand, F, z, edge, g, s, c = rw
            jl = tuple(pair_meta[k]) if pair_meta[k] is not None else None
            zp4 = F[:, O_PROP:O_PROP + min(5, NPROP)].copy() if PROPS and NPROP >= 3 else None
            td5 = (np.sqrt(np.maximum(F[:, O_PROP + NPROP], 0.0)) if PROPS else np.zeros(len(cand), np.float32)).astype(np.float32)
            out.append((cand, e_list[k], edge, g, s, c, np.logaddexp(0, z).astype(np.float32), pre_leave[k], pre_uc[k], jl,
                        (np.sqrt(np.maximum(F[:, O_PROP + NPROP + 1], 0.0)) if PROPS else np.zeros(len(cand), np.float32)).astype(np.float32), zp4, td5))
        if GOLD["on"] is not None:
            GOLD["on"].append([None if rw is None else {"s": rw[5], "cand": rw[0], "F": rw[1], "z": rw[2], "look": look[k], "e": out[k][1],
                                                        "uc": out[k][8], "jl": out[k][9]} for k, rw in enumerate(rows)])
        return out

    f0m, f0e = vo.f0_mid, vo.f0_end
    curve, c_off, c_max = (vo.curve, int(vo.curve_off), int(vo.curve_max)) if vo.curve is not None else (np.zeros(1), 0, 1)

    def net_cost(lu, ru, exact_bits=False):
        """learned join cost of every left unit in lu to every right unit in ru -> float32 (len(lu), len(ru)).
        Uses L2-cached BLAS SGEMM during tuning (100x less memory bandwidth than 3D broadcast), and exact 8-lane
        pairwise sum during --golden export so C parity stays 0-ULP."""
        lu = np.asarray(lu, np.int64)
        l1, r1 = np.minimum(lu + 1, n - 1), np.maximum(ru - 1, 0)
        if exact_bits:
            d_es = ((JE[lu][:, None, :] - JS[ru][None, :, :]) ** 2).sum(2)
            d_ee = ((JE[lu][:, None, :] - JE[r1][None, :, :]) ** 2).sum(2)
            d_ss = ((JS[l1][:, None, :] - JS[ru][None, :, :]) ** 2).sum(2)
        else:
            el, sr, er1, sl1 = JE[lu], JS[ru], JE[r1], JS[l1]
            el2 = (el * el).sum(1)[:, None]
            sr2 = (sr * sr).sum(1)[None, :]
            d_es = np.maximum(el2 + sr2 - np.float32(2.0) * (el @ sr.T), np.float32(0.0))
            d_ee = np.maximum(el2 + (er1 * er1).sum(1)[None, :] - np.float32(2.0) * (el @ er1.T), np.float32(0.0))
            d_ss = np.maximum((sl1 * sl1).sum(1)[:, None] + sr2 - np.float32(2.0) * (sl1 @ sr.T), np.float32(0.0))
        c1, c2 = cont[ru][None, :], cont[l1][:, None]
        d = (np.float32(2.0) * d_es + np.where(c1, d_ee, sp_[0])) + np.where(c2, d_ss, sp_[1])
        vl = (v_unit[lu] & (vo.f0_mid[lu] > 20))[:, None]
        vr = (v_unit[ru] & (vo.f0_end[ru] > 20))[None, :]
        df0 = np.where(vl & vr, np.abs(f0m_f[lu][:, None] - f0e_f[ru][None, :]) / np.float32(10.0), np.float32(0.0))
        vmis = (v_unit[lu][:, None] != v_unit[ru][None, :]).astype(np.float32)
        d = ((d + sp_[2] * df0) + sp_[3] * vmis).astype(np.float32)
        return (j_scale * d.astype(np.float64) + j_off).astype(np.float32)

    def coh_pen(lu_a, ru_a):
        lc_a, rc_a = cls[lu_a], cls[ru_a]
        lp_a, rp_a = lc_a >> 1, rc_a >> 1
        same_mid = ((lc_a & 1) == 0) & ((rc_a & 1) == 1) & (lp_a == rp_a) & (lp_a != pau)
        v_mid = (vo.f0_start[lu_a] > 20) | (vo.f0_mid[lu_a] > 20) | (vo.f0_start[ru_a] > 20) | (vo.f0_mid[ru_a] > 20)
        pen = np.where(same_mid, np.where(v_mid, 4.5, 2.2), 0.0)
        bnd = ((lc_a & 1) == 1) & ((rc_a & 1) == 0) & (lp_a != pau) & (rp_a != pau)
        v_lu = (vo.f0_start[lu_a] > 20) | (vo.f0_mid[lu_a] > 20)
        v_ru = (vo.f0_start[ru_a] > 20) | (vo.f0_mid[ru_a] > 20)
        rhcc = (rc_a & 1) * nl + rp_a
        cu_l = ctx[ru_a, 1]
        tl_ = np.where((cu_l >= 0) & (cu_l < nl), T[rhcc, 1, np.clip(lp_a, 0, nl - 1), np.clip(cu_l, 0, nl - 1)], np.float32(0.0))
        pen = pen + np.where(bnd & (~v_lu) & v_ru & (tl_ > np.float32(2.0)), 0.60 * (tl_ - np.float32(2.0)).astype(np.float64), 0.0)
        dl_l, dl_r = vo.dur_like[lu_a], vo.dur_like[ru_a]
        pen = pen + np.where((lp_a != pau) & (dl_l < 15), 0.35 * (15 - dl_l).astype(np.float64), 0.0)
        pen = pen + np.where((rp_a != pau) & (dl_r < 15), 0.35 * (15 - dl_r).astype(np.float64), 0.0)
        pen = pen + np.where((rp_a != pau) & (carrier_u[ru_a] != 0), 0.75 * carrier_u[ru_a].astype(np.float64), 0.0)
        return pen

    def decode(prep, wE, bL, force=False, wU=0.0, jt=None, cw=0.0, wP=0.0, wJ=0.0, wT=0.0,
               wLow=0.0, wLowFree=0.0, wLowVoiced=0.0, wF=0.0, wFree=0.0):
        """jt = (a, b, c): a recording change onto a pair the join table lists costs a + b * its table cost extra,
        onto an unlisted pair c extra (the real engine: 0, 1, 1000)."""
        wE, bL, wU, wP, wT = (np.float32(x) for x in (wE, bL, wU, wP, wT))
        wl, wlf, wlv = (np.float32(x) for x in (wLow, wLowFree, wLowVoiced))
        wf_, wfr_ = np.float32(wF), np.float32(wFree)
        cw, wJ = float(cw), float(wJ)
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
                cand, e, edge, g, _, _, c_stay, c_leave, uc, jl, td, *rest_p = prep[k]
                zp4 = rest_p[0] if rest_p else None
                td5 = rest_p[1] if len(rest_p) >= 2 else None
                st_td = wT * td if wT != np.float32(0.0) else np.zeros(len(cand), np.float32)
                if wf_ != np.float32(0.0):
                    if CONTOUR_V3 and zp4 is not None and zp4.shape[1] >= 3:
                        if wlv > np.float32(0.0) and zp4.shape[1] >= 4:
                            is_v = (uprops[cand, 3] - zp4[:, 3] * prop_sd[3]) >= wlv
                        else:
                            is_v = np.ones(len(cand), dtype=bool)
                        s2 = ((zp4[:, 0] * zp4[:, 0] + zp4[:, 1] * zp4[:, 1]) + zp4[:, 2] * zp4[:, 2]) / np.float32(3.0)
                        pf = np.sqrt(np.maximum(s2, np.float32(0.0))) - wfr_
                        st_td = st_td + np.where(is_v & (pf > np.float32(0.0)), wf_ * pf, np.float32(0.0))
                        if zp4.shape[1] >= 5:
                            if COHESIVE_V4:
                                pd = np.minimum(np.abs(zp4[:, 4]) - np.float32(2.0), np.float32(3.5))
                                st_td = st_td + np.where(pd > np.float32(0.0), (np.float32(0.15) * wf_) * pd, np.float32(0.0))
                            else:
                                pd = np.abs(zp4[:, 4]) - np.float32(0.75)
                                st_td = st_td + np.where(pd > np.float32(0.0), (np.float32(0.5) * wf_) * pd, np.float32(0.0))
                    elif td5 is not None:
                        d_f5 = td5 - wfr_
                        st_td = st_td + np.where(d_f5 > np.float32(0.0), wf_ * d_f5, np.float32(0.0))
                if wl != np.float32(0.0) and zp4 is not None and zp4.shape[1] >= 3:
                    d_low = (-((zp4[:, 0] + zp4[:, 1]) + zp4[:, 2])) / np.float32(3.0) - wlf
                    if wlv > np.float32(0.0) and zp4.shape[1] >= 4:
                        vtgt = uprops[cand, 3] - zp4[:, 3] * prop_sd[3]
                        d_low = np.where(vtgt < wlv, np.float32(0.0), d_low)
                    st_td = st_td + np.where(d_low > np.float32(0.0), wl * d_low, np.float32(0.0))
                if D is None:
                    D = (wE * e + wU * uc) + st_td
                    bps.append(None)
                else:
                    pc = prep[k - 1][0]
                    full[pc] = D
                    isc = cont[cand]
                    stay = np.where(isc, full[cand - 1], np.inf) + c_stay
                    lv = np.zeros(len(pc), np.float32)
                    ix = np.minimum(np.searchsorted(pc, cand - 1), len(pc) - 1)
                    ok = isc & (pc[ix] == cand - 1)
                    lv[ix[ok]] = c_leave[ok] + bL
                    Dl = D + lv
                    am = int(np.argmin(Dl))
                    src = np.full(len(cand), am, np.int32)
                    if jt is None and not cw and not wJ and not wP:
                        lc_p, rc_c0 = cls[pc], cls[cand]
                        if len(cand) and (lc_p[am] & 1) == 0 and ((rc_c0 & 1) == 1).any():
                            jump = np.full(len(cand), Dl[am], np.float32)
                            for rb in np.unique(rc_c0 >> 1):
                                bad_p = ((lc_p & 1) == 0) & ((lc_p >> 1) != rb)
                                if bad_p[am]:
                                    ok_idx = np.flatnonzero(~bad_p)
                                    rm = (rc_c0 >> 1) == rb
                                    if len(ok_idx):
                                        sub_am = int(ok_idx[int(np.argmin(Dl[ok_idx]))])
                                        src[rm] = sub_am
                                        jump[rm] = Dl[sub_am]
                                    else:
                                        jump[rm] = np.inf
                            jump = jump + wE * e
                        else:
                            jump = Dl[am] + wE * e
                    else:
                        ja, jb, jc_ = (np.float32(jt[0]), np.float32(jt[1]), float(jt[2])) if jt else (np.float32(0.0), np.float32(0.0), 0.0)
                        top_ = np.argsort(Dl, kind="stable")[:min(48, len(pc))]
                        totc = Dl[top_].astype(np.float64)[:, None] + np.broadcast_to(jc_, (len(top_), len(cand))).copy()
                        if cw:
                            pm = f0m[pc[top_]]
                            ce = f0e[cand]
                            ix_c = np.clip(ce[None, :] - c_off - pm[:, None], 0, c_max - 1)
                            cv = np.where((pm[:, None] >= 21) & (ce[None, :] > 20), curve[ix_c], 0.0)
                            totc = totc + cw * cv
                        if wJ and JN:
                            totc = totc + wJ * net_cost(pc[top_], cand, exact_bits=bool(arg("--golden", ""))).astype(np.float64)
                        if COHESIVE_V4:
                            totc = totc + coh_pen(pc[top_][:, None], cand[None, :])
                        if wP and jl is not None and len(jl[0]):
                            un = jl[2] < 0.0
                            if un.any():
                                inv_top = np.full(len(pc), -1, np.int32)
                                inv_top[top_] = np.arange(len(top_), dtype=np.int32)
                                rt = inv_top[jl[1][un]]
                                valid_rt = rt >= 0
                                if valid_rt.any():
                                    ci_u = jl[0][un][valid_rt]
                                    rt_u = rt[valid_rt]
                                    delta = (wP * (jl[3][un][valid_rt] - e[ci_u])).astype(np.float64)
                                    totc[rt_u, ci_u] += delta
                        lc_t = cls[pc[top_]][:, None]
                        rc_c = cls[cand][None, :]
                        bad_mid = ((lc_t & 1) == 0) & ((rc_c & 1) == 1) & ((lc_t >> 1) != (rc_c >> 1))
                        totc = np.where(bad_mid, np.inf, totc)
                        bi = np.argmin(totc, axis=0)
                        arrive = totc[bi, np.arange(len(cand))].astype(np.float32)
                        src = top_[bi].astype(np.int32)
                        if jt is not None and jl is not None and len(jl[0]):
                            lc_l = cls[pc[jl[1]]]
                            rc_l = cls[cand[jl[0]]]
                            ok_mid = ~(((lc_l & 1) == 0) & ((rc_l & 1) == 1) & ((lc_l >> 1) != (rc_l >> 1)))
                            ls_mask = (jl[2] >= 0.0) & ok_mid
                            if ls_mask.any():
                                l0, l1, l2, l3 = jl[0][ls_mask], jl[1][ls_mask], jl[2][ls_mask], jl[3][ls_mask]
                                vals = (Dl[l1] + ja) + jb * l2
                                if wP:
                                    vals = vals + wP * (l3 - e[l0])
                                tot_l = vals.astype(np.float64)
                                if cw:
                                    pmv, cev = f0m[pc[l1]], f0e[cand[l0]]
                                    tot_l = tot_l + cw * np.where((pmv >= 21) & (cev > 20), curve[np.clip(cev - c_off - pmv, 0, c_max - 1)], 0.0)
                                if COHESIVE_V4:
                                    if wJ and JN:
                                        tot_l = tot_l + 0.5 * wJ * net_parts_1d(pc[l1], cand[l0])[3].astype(np.float64)
                                    tot_l = tot_l + coh_pen(pc[l1], cand[l0])
                                g0 = np.r_[0, np.flatnonzero(l0[1:] != l0[:-1]) + 1]
                                g1 = np.r_[g0[1:], len(l0)]
                                vv = l0[g0]
                                cc = np.minimum.reduceat(tot_l, g0)
                                hit_m = tot_l == np.repeat(cc, g1 - g0)
                                idx_m = np.minimum(np.minimum.reduceat(np.where(hit_m, np.arange(len(l0), dtype=np.int32), len(l0)), g0), len(l0) - 1)
                                uu = l1[idx_m]
                                better = cc < arrive[vv].astype(np.float64)
                                arrive[vv[better]] = cc[better].astype(np.float32)
                                src[vv[better]] = uu[better]
                        jump = arrive + wE * e
                    gp = prep[k - 1][3]
                    if force and g >= 0 and gp >= 0:
                        if g == gp + 1 and cont[g]:
                            if np.isfinite(stay).any():
                                jump = np.full(len(cand), np.inf, np.float32)
                        else:
                            stay = np.full(len(cand), np.inf, np.float32)
                    bps.append(np.where(stay <= jump, cand - 1, pc[src]))
                    full[pc] = np.inf
                    D = (np.minimum(stay, jump) + wU * uc) + st_td
            u = int(prep[j][0][int(np.argmin(D))])
            for k in range(j, i - 1, -1):
                picks[k] = u
                if bps[k - i] is not None:
                    u = int(bps[k - i][int(np.searchsorted(prep[k][0], u))])
            i = j + 1
        return picks

    def exact(preps, wE, bL, wU=0.0, jt=None, cw=0.0, wP=0.0, wJ=0.0, wT=0.0):
        hit = tot = 0
        for prep in preps:
            picks = decode(prep, wE, bL, False, wU, jt, cw, wP, wJ, wT)
            for k, pz in enumerate(prep):
                if pz is not None and pz[3] >= 0:
                    tot += 1
                    hit += picks[k] == pz[3]
        return hit, tot

    # --golden DIR [--golden-clips N] [--golden-weights JSON]: reference values for the engine port (spfy's 2.1.5 mode).
    # DIR/bundle.npz: every per-voice table the search reads. DIR/<stem>.npz, for the first N test clips: every per-slot
    # value on the way to the picks (text structure, targets, candidates, feature rows, model scores, look-ahead, listed
    # pairs) and the picks themselves. Keys "<stretch>_<slot>_<what>".
    if arg("--golden", ""):
        gd = Path(arg("--golden", ""))
        gd.mkdir(parents=True, exist_ok=True)
        w = json.loads(arg("--golden-weights", '{"wE": 2.5, "bL": -1.0, "wU": 0.4, "jtb": 0.5, "jtc": 3.0, "cw": 0.3, "wP": 1.0, "wJ": 0.0, "wT": 0.0}'))
        w.setdefault("wJ", 0.0)
        w.setdefault("wT", 0.0)
        lk_ = np.array(sorted(list_of), np.int64)
        extra_b = {"v2_flags": (3 if VOICED_F0 else 1) | (4 if CONTOUR_V3 else 0) | (8 if COHESIVE_V4 else 0),
                   "K_alt": K_ALT, "K_prop": K_PROP if PROPS else 0,
                   "M_unlisted": M_UNLISTED if entry_j is not None else 0,
                   "P_unlisted": P_UNLISTED if entry_j is not None else 0, "compat": compat, "short_alt": short_alt}
        if COHESIVE_V4:
            extra_b["carrier"] = carrier_u
        if JN:
            extra_b.update(j_end=JE, j_start=JS, j_scal=jsc)
        np.savez(gd / "bundle.npz", cls=cls, cont=cont, ctx=ctx, T=T, llr=llr, U=U, sp=np.stack(sp), uprops=uprops, prop_sd=prop_sd, acz=acz,
                 ecols=ecols, phone_dur=phone_dur, f0_start=vo.f0_start, f0_mid=vo.f0_mid, f0_end=vo.f0_end, dur_like=vo.dur_like,
                 file_idx=vo.file_idx, jt_left=jt_left, jt_cost=jt_cost, jt_ptr=jt_ptr, curve=curve, curve_off=c_off, curve_max=c_max,
                 list_keys=lk_, list_ptr=np.r_[0, np.cumsum([len(list_of[k_][2]) for k_ in lk_])].astype(np.int64),
                 list_units=np.concatenate([list_of[k_][2] for k_ in lk_]), l2f=l2f, labels=np.array(labels), weights=json.dumps(w),
                 pau=pau, K=K, LA=LA, EXT=EXT, nl=nl, NF=NF, O_BRK=O_BRK, O_PROP=O_PROP, NPROP=NPROP, **extra_b)
        done = 0
        for stem, st, segs in loaded["test"]:
            if not st or not segs or done >= int(arg("--golden-clips", 3)):
                continue
            o_ = {"fe": str(FE / f"{stem}.fe"), "n_stretch": len(segs), "st_name": np.array([x[0] for x in st]), "st_cat": np.array([x[1] for x in st]),
                  "st_phrase": np.array([x[2] for x in st]), "st_edge": np.array([x[3] for x in st])}
            for nm, v_ in (("tg", tgt_of.get(id(st))), ("brk", brk_of.get(id(st))), ("props", prop_of.get(id(st))), ("propx", propx_of.get(id(st)))):
                if v_ is not None:
                    o_[nm] = np.asarray(v_)
            for i, seg in enumerate(segs):
                GOLD["on"] = []
                prep = prepare(st, seg)
                o_[f"{i}_slots"] = np.array([s for s, _, _ in seg])
                o_[f"{i}_picks"] = np.array(decode(
                    prep, w["wE"], w["bL"], False, wU=w["wU"], jt=(0.0, w["jtb"], w["jtc"]), cw=w["cw"], wP=w["wP"],
                    wJ=w["wJ"], wT=w["wT"], wLow=w.get("wLow", 0.0), wLowFree=w.get("wLowFree", 0.0),
                    wLowVoiced=w.get("wLowVoiced", 0.0), wF=w.get("wF", 0.0), wFree=w.get("wFree", 0.0),
                ))
                for k, gz in enumerate(GOLD["on"][0]):
                    if gz is None:
                        continue
                    c_, tl_, cat_, edge_ = target(st, gz["s"])
                    o_[f"{i}_{k}_tgt"] = np.array([c_, *tl_, cat_, edge_], np.int64)
                    for nm in ("cand", "F", "z", "look", "e", "uc"):
                        o_[f"{i}_{k}_{nm}"] = gz[nm]
                    if gz["jl"] is not None:
                        for nm, v_ in zip(("pair_cand", "pair_prev", "pair_cost", "pair_e"), gz["jl"]):
                            o_[f"{i}_{k}_{nm}"] = v_
            GOLD["on"] = None
            np.savez(gd / f"{stem}.npz", **o_)
            done += 1
            print(f"golden: {stem}: {len(segs)} stretches, {sum(len(s_) for s_ in segs)} slots", flush=True)
        print(f"golden values for {done} clips and the voice tables in {gd}", flush=True)
        return

    # prepared dev / test clips (candidates and every model's scores per slot) are saved next to the models, so a run
    # that only changes the search (--reuse-prep) skips straight to tuning
    prep_file =Path(SAVE or LOAD) / "prep.pkl" if (SAVE or LOAD) and not PRED else None
    dev_items = [(st, seg) for _, st, segs in loaded["dev"] if st for seg in segs]
    test_items = [(stem, st, seg) for stem, st, segs in loaded["test"] if st for seg in segs]

    def prep_item(i):
        PT["n"] = 1
        it = dev_items[i] if i < len(dev_items) else test_items[i - len(dev_items)][1:]
        return prepare(*it)

    if arg("--export-shortlists", ""):
        # per-slot candidate sets for mtcuf: the N best landing candidates plus the continuation of every unit kept at
        # the slot before. One JSON per clip: {"stem", "topn", "slots": {"<2 * phone + half>": [unit, ...]}}; each
        # worker writes its own clip (nothing is kept in memory, existing files are skipped)
        od, topn = Path(arg("--export-shortlists", "")), int(arg("--topn", 10))
        od.mkdir(parents=True, exist_ok=True)
        by_stem = {}
        for stem, st, segs in loaded["dev"] + loaded["test"]:
            if st and segs:
                by_stem[stem] = (st, segs)
        names = sorted(by_stem)

        def export_clip(i):
            PT["n"] = 1
            f = od / f"{names[i]}.json"
            if f.exists():
                return 0
            st, segs = by_stem[names[i]]
            d = {}
            for seg in segs:
                prev = None
                for z in prepare(st, seg):
                    if z is None:
                        prev = None
                        continue
                    keep = z[0][np.argsort(z[1])[:topn]]
                    if prev is not None:
                        nx = prev + 1
                        keep = np.union1d(keep, nx[np.isin(nx, z[0])])
                    prev = keep
                    d[str(int(z[4]))] = keep.tolist()
            f.write_text(json.dumps({"stem": names[i], "topn": topn, "slots": d}))
            return 1

        new = sum(pmap(export_clip, len(names), PROCS))
        lap("shortlists")
        print(f"shortlists for {len(names)} clips in {od} ({new} new; best {topn} landings + continuations)", flush=True)
        return
    if prep_file is not None and prep_file.exists() and "--reuse-prep" in sys.argv:
        allp = pickle.loads(prep_file.read_bytes())
        print(f"prepared clips loaded from {prep_file}", flush=True)
    else:
        n_prep = len(dev_items) + len(test_items)
        if n_prep and PROCS > 1:
            # Schedule longest stretches first with chunksize=1 so multi-minute broadcast clips never straggle at the end
            sizes_p = [len(dev_items[i][1]) if i < len(dev_items) else len(test_items[i - len(dev_items)][2]) for i in range(n_prep)]
            ord_p = np.argsort(-np.asarray(sizes_p)).tolist()
            global _POOL_FN
            _POOL_FN = prep_item
            with mp.get_context("fork").Pool(min(PROCS, n_prep)) as p_pool:
                res_ord = p_pool.map(_pool_call, ord_p, chunksize=1)
            allp = [None] * n_prep
            for idx_o, val_o in zip(ord_p, res_ord):
                allp[idx_o] = val_o
        else:
            allp = pmap(prep_item, n_prep, PROCS)
        if prep_file is not None and "--save-prep" in sys.argv:
            prep_file.write_bytes(pickle.dumps(allp, protocol=4))
    dev = allp[:len(dev_items)]
    lap("dev / test clips prepared")
    test = {}
    for (stem, _, _), pz_ in zip(test_items, allp[len(dev_items):]):
        test.setdefault(stem, []).append(pz_)
    gold = {}
    for stem, st, segs in loaded["test"]:
        if st:
            gold[stem] = ({s: g for seg in segs for s, g, _ in seg}, np.cumsum([e == 3 for _, _, _, e in st]))
    skip_pre = (arg("--grid", "") == "top" and "--no-diag" in sys.argv and "--no-stock" in sys.argv)
    if not skip_pre:
        def sweep(settings):
            """exact(dev, *s) for every s at once -> (index of the first best, its hits, half-phones scored)"""
            res = pmap(lambda i: exact(dev, *settings[i]), len(settings), PROCS)
            hs = [h for h, _ in res]
            i = int(np.argmax(hs))
            return i, hs[i], res[0][1], hs

        c_ = [(wE, bL) for wE in (0.15, 0.3, 0.5, 0.75, 1.0, 1.5, 2.5, 4.0) for bL in (-2.0, -1.0, 0.0, 1.0, 2.0, 3.0, 4.5)]
        i, h, t, _ = sweep(c_)
        best = (h, c_[i][0], c_[i][1], 0.0)
        if unit_m is not None:
            print(f"   without the per-unit term: entry weight {best[1]}, leaving {best[2]}, dev exact {100 * best[0] / max(t, 1):.1f}%", flush=True)
            for _ in range(2):
                c_ = [(best[1], best[2], wU) for wU in (0.05, 0.1, 0.2, 0.35, 0.5, 0.75, 1.0)]
                i, h, t, _ = sweep(c_)
                if h > best[0]:
                    best = (h, best[1], best[2], c_[i][2])
                c_ = [(wE, bL, best[3]) for wE in (0.3, 0.5, 0.75, 1.0, 1.5, 2.5, 4.0) for bL in (-2.0, -1.0, 0.0, 1.0, 2.0, 3.0)]
                i, h, t, _ = sweep(c_)
                if h > best[0]:
                    best = (h, c_[i][0], c_[i][1], best[3])
        _, wE, bL, wU = best
        jt = None
        if JT:
            bj = (best[0], None)
            c_ = [(wE, bL, wU, (a, b, cu)) for cu in (0.5, 1.0, 2.0, 3.0, 5.0, 8.0, 15.0) for b in (0.0, 0.5, 1.0, 2.0) for a in (0.0, 0.5)]
            i, h, t, _ = sweep(c_)
            if h > bj[0]:
                bj = (h, c_[i][3])
            jt = bj[1]
            if jt:
                c_ = [(wE2, bL2, wU, jt) for wE2 in (0.5, 0.75, 1.0, 1.5, 2.5, 4.0, 6.0) for bL2 in (-2.0, -1.0, 0.0, 1.0, 2.0)]
                i, h, t, _ = sweep(c_)
                if h > bj[0]:
                    bj, wE, bL = (h, jt), c_[i][0], c_[i][1]
            print(f"join table in the search: a listed pair costs {jt[0] if jt else '-'} + {jt[1] if jt else '-'} x its table cost, an unlisted pair "
                  f"{jt[2] if jt else '-'}; entry weight {wE}, leaving {bL}   (dev exact {100 * bj[0] / max(t, 1):.1f}%, without it {100 * best[0] / max(t, 1):.1f}%)", flush=True)
        print(f"tuned on {len(loaded['dev'])} dev clips: entry weight {wE}, extra cost for leaving {bL}, per-unit weight {wU}   "
              f"(dev exact {100 * best[0] / max(t, 1):.1f}%)", flush=True)

        lap("weights tuned on dev")
        eh = et = t3 = t10 = ej = 0
        wrong = np.zeros(6)
        diffs, pl, pl_ok = [], [], []
        # --no-diag skips the landing diagnostics (they only describe; nothing later depends on them)
        for stem, st, segs in (loaded["test"] if "--no-diag" not in sys.argv else []):
            if not st:
                continue
            for seg, prep in zip(segs, test[stem]):
                for k in range(1, len(prep)):
                    if prep[k] is None or prep[k - 1] is None:
                        continue
                    g, gp = prep[k][3], prep[k - 1][3]
                    if g < 0 or gp < 0 or (g == gp + 1 and cont[g]) or not (prep[k][0] == g).any():
                        continue
                    m = prep[k][0] != gp + 1
                    cand, e = prep[k][0][m], prep[k][1][m]
                    et += 1
                    rank = int((e < e[cand == g][0]).sum())
                    eh += rank == 0
                    t3 += rank < 3
                    t10 += rank < 10
                    if rank:
                        ch = int(cand[int(np.argmin(e))])
                        wrong += [1, vo.file_idx[ch] == vo.file_idx[g], abs(ch - g) <= 2, g < ch,
                                  vo.file_idx[ch] == vo.file_idx[gp], vo.file_idx[g] == vo.file_idx[gp]]
                        c, tl, cat, edge = target(st, seg[k][0])
                        pair = np.array([g, ch])
                        F0 = feats(c, tl, cat, edge, pair, st, seg[k][0])
                        Fp = np.c_[F0, lookahead(st, seg, k, pair, F0)] if LA else F0
                        diffs.append(Fp[0] - Fp[1])
                        pl.append((plays[g], plays[ch]))
                    else:
                        pl_ok.append(plays[g])
                    if entry_j is not None:
                        c, tl, cat, edge = target(st, seg[k][0])
                        F0 = feats(c, tl, cat, edge, cand, st, seg[k][0])
                        Fx = np.c_[F0, lookahead(st, seg, k, cand, F0), joinf(gp, cand)] if LA else np.c_[F0, joinf(gp, cand)]
                        ej += cand[int(np.argmax(entry_j.predict(Fx, raw_score=True)))] == g
        off_ = tot_ = 0
        for ps in test.values():
            for prep in ps:
                for pz in prep:
                    if pz is not None and pz[3] >= 0:
                        tot_ += 1
                        off_ += bool((pz[0] == pz[3]).any())
        print(f"   2.1.5's unit is among the candidates at {100 * off_ / max(tot_, 1):.1f}% of {tot_} gold half-phones; candidates per slot median "
              f"{int(np.median([len(pz[0]) for ps in test.values() for prep in ps for pz in prep if pz is not None]))}")
        print(f"   entry choice alone, at 2.1.5's own {et} recording changes on the test clips: its unit is the model's first choice "
              f"{100 * eh / max(et, 1):.1f}%, in its first 3 {100 * t3 / max(et, 1):.1f}%, first 10 {100 * t10 / max(et, 1):.1f}%"
              + (f"; with join features to the unit before (2.1.5's own): first choice {100 * ej / max(et, 1):.1f}%" if entry_j is not None else ""))
        if diffs:
            D = np.array(diffs, np.float64)
            pl = np.array(pl)
            eff = D.mean(0) / (D.std(0) + 1e-9)
            top = np.argsort(-np.abs(eff))[:12]
            print("      2.1.5's unit minus the model's wrong pick, mean difference in standard deviations: "
                  + ", ".join(f"{fn[i] if i < len(fn) else i} {eff[i]:+.2f}" for i in top))
            print(f"      how often 2.1.5 plays each unit in the {len(loaded['train'])} training clips: 2.1.5's unit median {int(np.median(pl[:, 0]))}, "
                  f"never {100 * np.mean(pl[:, 0] == 0):.0f}%; the model's wrong pick median {int(np.median(pl[:, 1]))}, never "
                  f"{100 * np.mean(pl[:, 1] == 0):.0f}%; where the model is right, the unit's median {int(np.median(pl_ok)) if pl_ok else 0}, "
                  f"never {100 * np.mean(np.array(pl_ok) == 0) if pl_ok else 0:.0f}%")
        w = max(wrong[0], 1)
        print(f"      when it is wrong ({int(wrong[0])}): its pick is in the same recording as 2.1.5's {100 * wrong[1] / w:.0f}%, within 2 units of it "
              f"{100 * wrong[2] / w:.0f}%; 2.1.5's unit comes earlier in the database {100 * wrong[3] / w:.0f}%; the model's pick stays in the recording "
              f"just left {100 * wrong[4] / w:.0f}%, 2.1.5's does {100 * wrong[5] / w:.0f}%")
        lap("landing diagnostics on test")
        cw = 0.0
        if "--curve" in sys.argv:
            c_ = [(wE, bL, wU, jt, c2) for c2 in (0.0, 0.15, 0.3, 0.6, 1.2, 2.4, 5.0, 10.0)]
            i, h, t, hs = sweep(c_)
            h0 = hs[0]
            for s_, h_ in zip(c_[1:], hs[1:]):
                print(f"      pitch-step table on every change, weight {s_[4]}: dev exact {100 * h_ / max(t, 1):.1f}%", flush=True)
            bc = (h, c_[i][4])
            cw = bc[1]
            print(f"pitch-step table on every recording change: best weight {cw}   (dev exact {100 * bc[0] / max(t, 1):.1f}%, without it {100 * h0 / max(t, 1):.1f}%)", flush=True)
        modes = {"free search": lambda prep: decode(prep, wE, bL, False, wU, jt, cw), "2.1.5's cut points given": lambda prep: decode(prep, wE, bL, True, wU, jt, cw)}
        picks = {m: {} for m in modes}
        types = np.zeros(4)
        for stem, st, segs in loaded["test"]:
            if not st:
                continue
            for m, fnc in modes.items():
                d = {}
                for seg, prep in zip(segs, test[stem]):
                    pk = fnc(prep)
                    for q, ((s, _, _), u) in enumerate(zip(seg, pk)):
                        d[s] = u
                        if m == "free search" and q and pk[q - 1] >= 0 and u >= 0 and u != pk[q - 1] + 1 and prep[q] is not None:
                            types[prep[q][2]] += 1
                picks[m][stem] = d
        print("   free search changes recording: " + ", ".join(f"{EDGE[q]} {100 * types[q] / max(types.sum(), 1):.0f}%" for q in range(4)))

    TERMS = ["join table", "pitch table on every jump"] + (["per-unit score"] if unit_m is not None else []) \
        + (["previous-unit join"] if entry_j is not None else []) + (["learned join cost for every pair"] if JN else []) \
        + (["distance to learned targets"] if PROPS and "--target-term" in sys.argv else [])

    def measure(pk):
        """-> (units exact %, whole words exact %, recording changes per 100 half-phones)"""
        hit = tot = wh = wt = cuts = pairs = 0
        for stem, (g, wid) in gold.items():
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
        return 100 * hit / max(tot, 1), 100 * wh / max(wt, 1), 100 * cuts / max(pairs, 1)

    def grid_row(i, par=False):
        """One on/off combination of the search-level terms: tune its weights on the dev clips, score the test clips.
        par: called from the main process, so the values of one weight are tried at once in worker processes."""
        PT["n"] = 0 if par else 1
        on = [t for b_, t in enumerate(TERMS) if i >> b_ & 1]
        net_on = "learned join cost for every pair" in on
        p = {"wE": 2.5, "bL": 0.0, "jtb": 0.5, "jtc": 5.0, "cw": 0.3, "wU": 0.4, "wP": 1.0, "wJ": 0.5, "wT": 0.2}
        # --grid-fixed JSON: score the test clips with these weights as given (a packed model's own), no tuning on dev
        fixed = arg("--grid-fixed", "")
        if fixed:
            p.update(json.loads(fixed))
        rounds = 0 if fixed else 3
        use ={"wE", "bL"} | ({"jtb", "jtc"} if "join table" in on else set()) | ({"cw"} if "pitch table on every jump" in on else set()) \
            | ({"wU"} if "per-unit score" in on else set()) | ({"wP"} if "previous-unit join" in on else set()) | ({"wJ"} if net_on else set()) \
            | ({"wT"} if "distance to learned targets" in on else set())
        gr = {"wE": (0.5, 1.0, 1.5, 2.5, 4.0, 6.0), "bL": (-2.0, -1.0, 0.0, 1.0, 2.5, 4.0),
              "jtb": (0.0, 0.25, 0.5, 1.0),
              "jtc": (2.5, 4.0, 6.0, 9.0, 14.0),
              "cw": (0.0, 0.15, 0.3, 0.6, 1.2), "wU": (0.2, 0.5, 0.8, 1.1, 1.4),
              "wP": (0.5, 1.0, 2.0, 3.5), "wJ": (0.0, 0.25, 0.5, 1.0, 2.0),
              "wT": (0.0, 0.15, 0.3, 0.45, 0.6)}

        def kw(q):
            return dict(wU=q["wU"] if "wU" in use else 0.0, jt=(0.0, q["jtb"], q["jtc"]) if "jtc" in use else None,
                        cw=q["cw"] if "cw" in use else 0.0, wP=q["wP"] if "wP" in use else 0.0, wJ=q["wJ"] if "wJ" in use else 0.0,
                        wT=q["wT"] if "wT" in use else 0.0)

        test_flat = [(stem, seg, prep) for stem, st, segs in loaded["test"] if st for seg, prep in zip(segs, test[stem])]

        if par and (len(dev) or len(test_flat)):
            # One persistent forked worker pool for the entire coordinate-ascent + test decode (no repeated 24 GB fork/munmap storms)
            global _GRID_CTX
            _GRID_CTX = (dev, decode, kw, test_flat)
            nd, nt = len(dev), len(test_flat)
            with mp.get_context("fork").Pool(PROCS) as pool:
                best = sum(pool.map(_grid_eval_dev, [(di, p) for di in range(nd)], chunksize=max(1, nd // (PROCS * 2)))) if nd else 0
                for _ in range(rounds):
                    for key in ("bL", "jtc", "wE", "wU", "jtb", "wP", "wJ", "cw", "wT"):
                        if key not in use:
                            continue
                        qs = [{**p, key: v} for v in gr[key] if v != p[key]]
                        if not qs or not nd:
                            continue
                        tasks_d = [(di, q_) for q_ in qs for di in range(nd)]
                        part = pool.map(_grid_eval_dev, tasks_d, chunksize=max(1, len(tasks_d) // (PROCS * 4)))
                        hs = [sum(part[j_ * nd:(j_ + 1) * nd]) for j_ in range(len(qs))]
                        j = int(np.argmax(hs))
                        if hs[j] > best:
                            best, p = hs[j], qs[j]
                decs = pool.map(_grid_eval_test, [(ti, bool(f_), p) for f_ in (0, 1) for ti in range(nt)],
                                chunksize=max(1, (2 * nt) // (PROCS * 4))) if nt else []
            _GRID_CTX = None
            res_out, free_pk = [], {}
            for f_ in (0, 1):
                pk = {stem: {} for stem, st, _ in loaded["test"] if st}
                for ti, (stem, seg, _) in enumerate(test_flat):
                    for (s, _, _), u in zip(seg, decs[f_ * nt + ti]):
                        pk[stem][int(s)] = int(u)
                if f_ == 0:
                    free_pk = pk
                res_out.append(measure(pk))
            return on, {k: p[k] for k in sorted(use)}, res_out, free_pk

        def dev_hits(q):
            return sum(decode(prep, q["wE"], q["bL"], False, **kw(q))[k] == pz[3]
                       for prep in dev for k, pz in enumerate(prep) if pz is not None and pz[3] >= 0)

        best = dev_hits(p)
        for _ in range(rounds):
            for key in ("bL", "jtc", "wE", "wU", "jtb", "wP", "wJ", "cw", "wT"):
                if key not in use:
                    continue
                qs = [{**p, key: v} for v in gr[key] if v != p[key]]
                if not qs:
                    continue
                hs = [dev_hits(q_) for q_ in qs]
                j = int(np.argmax(hs))
                if hs[j] > best:
                    best, p = hs[j], qs[j]
        res_out, free_pk = [], {}
        for f_ in (0, 1):
            pk = {}
            for stem, st, segs in loaded["test"]:
                if not st:
                    continue
                d = {}
                for seg, prep in zip(segs, test[stem]):
                    for (s, _, _), u in zip(seg, decode(prep, p["wE"], p["bL"], bool(f_), **kw(p))):
                        d[int(s)] = int(u)
                pk[stem] = d
            if f_ == 0:
                free_pk = pk
            res_out.append(measure(pk))
        return on, {k: p[k] for k in sorted(use)}, res_out, free_pk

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

    if not skip_pre:
        # free search against 2.1.5, transition by transition: is it still on 2.1.5's unit, and does it make the same move?
        t = np.zeros((2, 2, 3))
        for stem, (g, _) in gold.items():
            d = picks["free search"][stem]
            for s, u in g.items():
                up = g.get(s - 1, -1)
                if u < 0 or up < 0 or d.get(s, -1) < 0 or d.get(s - 1, -1) < 0:
                    continue
                on = int(d[s - 1] == up)
                gstay = int(u == up + 1 and cont[u])
                t[on, gstay] += [1, d[s] == d[s - 1] + 1, d[s] == u]
        a = t[1]
        b = t[0].sum(0)
        print(f"   free search, while it is on 2.1.5's unit ({100 * a[:, 0].sum() / max(t[:, :, 0].sum(), 1):.1f}% of transitions): where 2.1.5 stays it "
              f"leaves {100 * (1 - a[1, 1] / max(a[1, 0], 1)):.1f}% of {int(a[1, 0])}; where 2.1.5 leaves it stays {100 * a[0, 1] / max(a[0, 0], 1):.1f}% of "
              f"{int(a[0, 0])} and lands on 2.1.5's next unit {100 * a[0, 2] / max(a[0, 0], 1):.1f}%")
        print(f"   free search, once it is off 2.1.5's unit ({int(b[0])} transitions): it changes recording at {100 * (1 - b[1] / max(b[0], 1)):.1f}% of them "
              f"and is back on 2.1.5's unit after {100 * b[2] / max(b[0], 1):.1f}%")
        lap("pitch table tuned, test clips decoded")
        print(f"TEST, {len(gold)} clips:")
        tally("2.1.5 itself (gold)", {k: v[0] for k, v in gold.items()})
        for m in modes:
            tally("chain model, " + m, picks[m])
    if "--no-stock" not in sys.argv:
        import donna_census as DC
        from concurrent.futures import ThreadPoolExecutor
        # what stock 3.0.5 plays for a clip never changes: rendered once, kept on disk
        sc_dir = Path(arg("--stock-cache", "/home/wags/ctmp/s2lab/fit/stock_cache"))
        sc_dir.mkdir(parents=True, exist_ok=True)

        def stock_clip(it):
            stem, st, _ = it
            f = sc_dir / f"{stem}.json"
            if f.exists():
                played = json.loads(f.read_text())
            else:
                text = DC.crs_times((TEXTS / f"{stem}.txt").read_text(encoding="utf-8", errors="replace"))
                _, slots = DC.render(VD, text, {})
                played = [int(s_["played"]) for s_ in slots]
                f.write_text(json.dumps(played))
            return stem, played if len(played) == 2 * len(st) else None

        with ThreadPoolExecutor(12) as ex:
            stock = {stem: dict(enumerate(pl_)) for stem, pl_ in ex.map(stock_clip, [it for it in loaded["test"] if it[1]]) if pl_ is not None}
        tally(f"stock 3.0.5, no pins ({len(stock)} clips)", stock)
        lap("stock 3.0.5 rendered")
        if arg("--dump-picks", ""):
            # per test clip, per slot: 2.1.5's unit (-1 = not confident), the model's free-search unit, stock 3.0.5's
            Path(arg("--dump-picks", "")).write_text(json.dumps({stem: {
                "gold": {int(s): int(u) for s, u in gold[stem][0].items()},
                "model": {int(s): int(u) for s, u in picks["free search"][stem].items()},
                "stock": {int(s): int(u) for s, u in stock.get(stem, {}).items()}} for stem in gold}))
    if "--grid" in sys.argv:
        combos = [i for i in range(1 << len(TERMS)) if not ("previous-unit join" in TERMS and i >> TERMS.index("previous-unit join") & 1
                                                             and not i >> TERMS.index("join table") & 1)]
        # --grid top: only everything switched on (the row a normal experiment is judged by)
        TOP = sys.argv[sys.argv.index("--grid") + 1:sys.argv.index("--grid") + 2] == ["top"]
        if TOP:
            combos = [combos[-1]]
        print(f"{'ALL TERMS ON' if TOP else 'EVERY ON/OFF COMBINATION OF THE SEARCH-LEVEL TERMS'} ({len(combos)} combinations; weights tuned on the dev clips each time):")
        print(f"   {'terms switched on':78} {'whole words':>11} {'units':>7} {'changes/100':>12}   {'cut points given: words':>24} {'units':>7}")
        rows_ = [grid_row(c, True) for c in combos] if TOP else pmap(lambda j: grid_row(combos[j]), len(combos), PROCS)
        for on, p_, (fr, fo), _ in sorted(rows_, key=lambda r_: -r_[2][0][1]):
            print(f"   {(', '.join(on) or 'none (landing + stay/leave models only)'):78} {fr[1]:10.1f}% {fr[0]:6.1f}% {fr[2]:12.1f}   {fo[1]:23.1f}% {fo[0]:6.1f}%   {p_}", flush=True)
        lap("every combination of search terms")
        if TOP and arg("--dump-picks", "") and "--no-stock" not in sys.argv:
            # the picks file then holds the first row's search (all terms on) instead of the plain one
            free_pk0 = rows_[0][3]
            out_ = {stem: {"gold": {int(s): int(u) for s, u in gold[stem][0].items()}, "model": free_pk0.get(stem, {}),
                           "stock": {int(s): int(u) for s, u in stock.get(stem, {}).items()}} for stem in gold}
            Path(arg("--dump-picks", "")).write_text(json.dumps(out_))


if __name__ == "__main__":
    main()
