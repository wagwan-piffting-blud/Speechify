"""If 2.1.5's pitch is predictable from the text, are the other PROPERTIES of the unit it plays predictable too, and
do the predicted properties single out the unit? This is how a unit-selection engine is meant to work (predict
targets, pick the unit nearest to them), with the targets learned from what 2.1.5 actually played instead of taken
from 3.0.5's trees. No unit numbers, words or recordings are inputs or outputs: inputs are the sound and its four
neighbours, stress / accent / position, the phrase-break features and 3.0.5's own targets; outputs are properties
of the unit (pitch at start / middle / end, length, spectral shape).
Probe, with no search at all: for every half-phone of the test clips where 2.1.5's unit is known, predict the
properties, then rank EVERY unit of that sound and half by distance to the prediction.
  source tom_env.sh; python target_probe.py [--trees 400] [--save DIR]"""
import json
import os
import sys
from pathlib import Path

import lightgbm as lgb
import numpy as np

import fe_breaks as FB
from break_forms import parse
from ccos_cmp import load
from compat_sounds import build_compat
from gap_anatomy import keys_of
from prsl_audit import own_keys
from rank_fit import Voice
from tom_choice import ACOUSTIC, DENSE, FE, SPLIT, VD, arg
from tom_decode import fe_struct

TG = Path(os.environ.get("S215_TG", "/home/wags/ctmp/s2lab/tgt/tom"))


def main():
    from concurrent.futures import ThreadPoolExecutor
    import re
    import zlib
    n_trees = int(arg("--trees", 400))
    n_f0_trees = int(arg("--f0-trees", n_trees))
    vo = Voice(VD)
    n = vo.n
    labels, _ = load(next(VD.glob("*.vin")))
    id_of = {nm: i for i, nm in enumerate(labels) if nm}
    _, half = own_keys(vo)
    cls = vo.phone_center * 2 + np.where(half >= 0, half, 1)
    compat, _ = build_compat(labels, cls)
    n_classes = compat.shape[0]
    ac = np.nan_to_num(np.load(ACOUSTIC).astype(np.float64))
    st12 = lambda v: np.where(v > 20, 12 * np.log2(np.maximum(v, 1.0) / 100.0), 0.0)  # noqa: E731
    voiced = ((vo.f0_start > 0) | (vo.f0_mid > 20)).astype(np.float64)
    # Disk layout (viterbi.h): f0_end = onset (start), f0_start = center (middle), f0_mid = offset (end).
    # Keep columns 0..2 in true chronological order (start, middle, end) so they match pnames and clip_pitch.py.
    props = np.c_[st12(vo.f0_end.astype(float)), st12(vo.f0_start.astype(float)), st12(vo.f0_mid.astype(float)), voiced,
                  np.log(np.maximum(vo.dur_like.astype(float), 1.0)), ac]
    pnames = ["pitch start", "pitch middle", "pitch end", "voiced", "length (log)"] + [f"spectral shape {i}" for i in range(ac.shape[1])]
    # --edge-props FILE.npz: also predict how the unit sounds at its two edges (the vectors jc_net.py learned from the
    # join table), the first --edge-dims numbers of each
    if arg("--edge-props", ""):
        ev = np.load(arg("--edge-props", ""))
        kd = int(arg("--edge-dims", 12))
        for nm, M in (("start edge", ev["start"]), ("end edge", ev["end"])):
            # the directions the edge vectors vary most in, so a few numbers carry most of them
            Mc = M - M.mean(0)
            _, _, Vt = np.linalg.svd(Mc[::17], full_matrices=False)
            props = np.c_[props, Mc @ Vt[:kd].T]
            pnames += [f"{nm} {i}" for i in range(kd)]
    # --more-props: also the unit's own prosodic/syllable position labels (never recording offsets/lengths, which
    # memorize exact unit numbers on seen forecast templates and fail on unseen warning sentences)
    if "--more-props" in sys.argv:
        from tom_choice import SP
        extra = [getattr(vo, k).astype(float) for k in SP]
        props = np.c_[props, np.stack(extra, 1)]
        pnames += [f"label {k}" for k in SP]
    if arg("--save", ""):
        # the selector reads the units' property table from the folder, so it always matches the models there
        Path(arg("--save", "")).mkdir(parents=True, exist_ok=True)
        np.save(f"{arg('--save', '')}/unit_props.npy", props.astype(np.float32))
        Path(f"{arg('--save', '')}/names.json").write_text(json.dumps(pnames))
        if "--write-props-only" in sys.argv:
            return
    rng = np.random.default_rng(1)
    stems = sorted(p.stem for p in DENSE.glob("*.json") if (FE / f"{p.stem}.fe").exists())
    stems = rng.permutation(stems).tolist()
    train, test = stems[:SPLIT[0]], stems[SPLIT[1]:SPLIT[2]]

    seen_ctx = set()
    is_new = []
    # --audio-labels DIR (clip_pitch.py output): where the decode does NOT know 2.1.5's unit, the pitch measured from
    # 2.1.5's own audio is the label for the pitch properties (0-3), so stretches that can never be labelled teach the
    # targets too. --audio-eval DIR: only score on them. --only-props N --base DIR: train properties 0..N-1 here and
    # take the rest from the models in DIR (same options as they were trained with).
    AUD = arg("--audio-labels", "") or arg("--audio-eval", "")
    AUD_EXTRA = arg("--extra-audio", "")
    MAX_EXTRA_AUD = int(arg("--max-extra-audio", 80))
    AUD_TRAIN = bool(arg("--audio-labels", ""))
    ONLY = int(arg("--only-props", 0))
    BASE = arg("--base", "")
    hz_map = json.loads((Path(AUD) / "_map.json").read_text()) if AUD else None
    hz_map_extra = (json.loads((Path(AUD_EXTRA) / "_map.json").read_text())
                    if AUD_EXTRA and (Path(AUD_EXTRA) / "_map.json").exists() else hz_map)

    SONORANTS = {"aa", "ae", "ah", "ao", "aw", "ax", "ay", "eh", "er", "ey", "ih", "ix", "iy", "ow", "oy", "uh", "uw",
                 "el", "en", "em", "m", "n", "ng", "l", "r", "w", "y"}

    voice_med_f0 = float(np.median(vo.f0_start[vo.f0_start > 20])) if (vo.f0_start > 20).any() else 118.0

    def audio_rows(stem, st, d, bk, tg, conf, aud_dir=AUD, hmap=hz_map, cap=0, is_extra_aud=False):
        cpf = Path(aud_dir) / f"{stem}.npy"
        if not cpf.exists() or hmap is None:
            return np.zeros((0, 13 + FB.NB + 4), np.float32), np.zeros((0, 4))
        cp = np.load(cpf)
        known = {2 * q["p"] + q["h"] for q in d["positions"] if q["conf"] >= conf}
        last_phr = st[-1][2] if st else -1
        X, Y = [], []
        for s in range(min(len(cp), 2 * len(st))):
            p, h = divmod(s, 2)
            name, cat, phr, edge = st[p]
            c = id_of.get(name, -1)
            # Off-air cycle clips are frequently stream-cropped mid-sentence on their final phrase (stamping L-L% onto a
            # rising comma continuation), and sub-60 Hz L-L% glottal fry can harmonic-lock trackers >4 steps above median.
            if is_extra_aud and phr == last_phr:
                continue
            if s in known or c < 0 or cp[s, 5] < 1 or 0.2 < cp[s, 3] < 0.7 or (cp[s, 3] >= 0.7 and cp[s, 1] <= 0):
                continue
            if is_extra_aud and cp[s, 3] >= 0.7 and bk[p, 0] == 1 and bk[p, 3] == 1 and bk[p, 7] <= 2:
                if float(hmap["a"] + hmap["b"] * np.log(max(float(cp[s, 1]), 1.0))) > voice_med_f0 + 4.0:
                    continue
            # Vowels/sonorants are >98% voiced in the studio DB; unvoiced Parselmouth frames there are coarticulation
            # dropout next to fricatives/stops (e.g. 'sh ix' in 'National'), never unvoiced 0.0 studio units.
            if cp[s, 3] < 0.7 and name in SONORANTS:
                continue
            ctx = [id_of.get(st[k][0], -1) if 0 <= k < len(st) and st[k][2] == phr else -2 for k in (p - 3, p - 2, p - 1, p + 1, p + 2, p + 3)]
            t = tg[s]
            X.append([c, h, cat % 12, (cat // 12) % 5, (cat // 60) % 4, cat // 240, edge, *ctx, *bk[p].tolist(),
                      *(t[:4] if not np.isnan(t[0]) else [-1, -1, -1, -1])])
            if cp[s, 3] >= 0.7:
                Y.append([*(float(st12(np.array(hmap["a"] + hmap["b"] * np.log(x)))) if x > 0 else 0.0 for x in cp[s, :3]), 1.0])
            else:
                Y.append([0.0, 0.0, 0.0, 0.0])
        Xa = np.array(X, np.float32).reshape(-1, 13 + FB.NB + 4)
        Ya = np.array(Y, np.float64).reshape(-1, 4)
        if cap > 0 and len(Xa) > cap:
            import zlib
            idx = np.sort(np.random.default_rng(zlib.crc32(stem.encode())).choice(len(Xa), cap, replace=False))
            Xa, Ya = Xa[idx], Ya[idx]
        return Xa, Ya

    def rows(stem, fe_d=FE, dense_d=DENSE, tg_d=TG, conf=1.0, want_keys=False):
        """want_keys=True: also return per-row word context keys for seen/new accounting."""
        st = fe_struct(fe_d / f"{stem}.fe")
        d = json.loads((dense_d / f"{stem}.json").read_text())
        if len(st) != d["n_phones"]:
            return None
        bk = FB.breaks(fe_d / f"{stem}.fe")
        tg = np.load(tg_d / f"{stem}.npy") if (tg_d / f"{stem}.npy").exists() else None
        if len(bk) != len(st) or tg is None or len(tg) != 2 * len(st):
            return None
        key_of = {}
        if want_keys:
            words, _ = parse(fe_d / f"{stem}.fe")
            for (k1, _), (w, ph, tone, brk, p0) in zip(keys_of(words), words):
                for i in range(len(ph)):
                    key_of[p0 + i] = k1
        X, U, row_keys = [], [], []
        for q in d["positions"]:
            u, p, h = q["unit"], q["p"], q["h"]
            name, cat, phr, edge = st[p]
            c = id_of.get(name, -1)
            tc = c * 2 + h
            if q["conf"] < conf or q["conf"] >= 50 or not 0 <= u < n or c < 0 or tc >= n_classes or not compat[tc, cls[u]]:
                continue
            ctx = [id_of.get(st[k][0], -1) if 0 <= k < len(st) and st[k][2] == phr else -2 for k in (p - 3, p - 2, p - 1, p + 1, p + 2, p + 3)]
            t = tg[2 * p + h]
            X.append([c, h, cat % 12, (cat // 12) % 5, (cat // 60) % 4, cat // 240, edge, *ctx, *bk[p].tolist(),
                      *(t[:4] if not np.isnan(t[0]) else [-1, -1, -1, -1])])
            U.append(u)
            if want_keys:
                row_keys.append(key_of.get(p))
        if fe_d == FE and AUD:
            Xa, Ya = audio_rows(stem, st, d, bk, tg, conf, AUD, hz_map, 0, False)
        elif fe_d != FE and AUD_EXTRA:
            Xa, Ya = audio_rows(stem, st, d, bk, tg, conf, AUD_EXTRA, hz_map_extra, MAX_EXTRA_AUD, True)
        else:
            Xa, Ya = np.zeros((0, 13 + FB.NB + 4), np.float32), np.zeros((0, 4))
        return np.array(X, np.float32).reshape(-1, 13 + FB.NB + 4), np.array(U, np.int64), Xa, Ya, row_keys

    # Load all clean train, extra, and test clips ONCE in parallel threads; --all-folds then runs main + fold0 + fold1 in-memory.
    _base_stem = lambda s_: re.sub(r"^x_(.*)_\d+$", r"\1", s_)  # noqa: E731
    need_keys = ("--no-rank-eval" not in sys.argv) and (not ONLY or "--fast-only" not in sys.argv)
    with ThreadPoolExecutor(16) as io_pool:
        raw_train = list(io_pool.map(lambda s: rows(s, want_keys=need_keys), train))
        raw_test = list(io_pool.map(lambda s: rows(s, want_keys=need_keys), test))
        raw_extra = []
        if arg("--extra", ""):
            fe_x, dense_x, tg_x, conf_x = arg("--extra", "").split(",")
            ex_paths = [p for p in sorted(Path(dense_x).glob("*.json"))
                        if not ("--skip-x-pins" in sys.argv and p.stem.startswith("x_"))
                        and not ("--dedup-x-pins" in sys.argv and re.match(r"^x_.*_([2-9]|\d\d+)$", p.stem))
                        and (Path(fe_x) / f"{p.stem}.fe").exists()]
            raw_extra = list(zip(
                [p.stem for p in ex_paths],
                io_pool.map(lambda p: rows(p.stem, Path(fe_x), Path(dense_x), Path(tg_x), float(conf_x), False), ex_paths),
            ))

    all_clean_tr = [(i, r) for i, r in enumerate(raw_train) if r is not None and len(r[1])]
    all_extra_tr = [(st_x, _base_stem(st_x), r_x) for st_x, r_x in raw_extra if r_x is not None and len(r_x[1])]
    te = [r for r in raw_test if r is not None and len(r[1])]
    Xe, Ue = np.concatenate([r[0] for r in te]), np.concatenate([r[1] for r in te])
    Xae, Yae = np.concatenate([r[2] for r in te]), np.concatenate([r[3] for r in te])

    folds_to_run = [-1, 0, 1] if "--all-folds" in sys.argv else [int(arg("--fold", -1))]
    for FOLD in folds_to_run:
        seen_ctx.clear()
        is_new.clear()
        tr_clean = [r for i, r in all_clean_tr if FOLD < 0 or i % 2 != FOLD]
        if need_keys and FOLD < 0:
            for r in tr_clean:
                seen_ctx.update(r[4])
            for r in te:
                is_new.extend(k_ not in seen_ctx for k_ in r[4])
        n_clean_clips = len(tr_clean)
        n_clean = sum(len(r[1]) for r in tr_clean)
        ex, ex_val_flags = [], []
        if arg("--extra", ""):
            fe_x, dense_x, tg_x, conf_x = arg("--extra", "").split(",")
            for st_x, bs, r_ex in all_extra_tr:
                if FOLD >= 0 and zlib.crc32(bs.encode()) % 2 == FOLD:
                    continue
                ex.append(r_ex)
                ex_val_flags.append((bs == st_x) and (zlib.crc32(bs.encode()) % 10 == 0))
            print(f"[fold={FOLD}] {sum(len(r[1]) for r in ex)} more half-phones from {len(ex)} extra clips ({dense_x}, confidence >= {conf_x})", flush=True)
        tr = tr_clean + ex
        Xt, Ut = np.concatenate([r[0] for r in tr]), np.concatenate([r[1] for r in tr])
        use_clean_val_only = n_clean_clips >= 50
        clip_is_val = [(ci % 10 == 0) if ci < n_clean_clips else (False if use_clean_val_only else ex_val_flags[ci - n_clean_clips])
                       for ci in range(len(tr))]
        v = np.concatenate([np.full(len(r[1]), clip_is_val[ci], dtype=bool) for ci, r in enumerate(tr)])
        va_aud = np.concatenate([np.full(len(r[3]), clip_is_val[ci], dtype=bool) for ci, r in enumerate(tr)])
        print(f"[fold={FOLD}] {len(Ut)} half-phones with a known 2.1.5 unit to learn from ({int(v.sum())} in held-out val clips), "
              f"{len(Ue)} to score on ({len(te)} test clips); {props.shape[1]} properties", flush=True)
        cat_cols = [0, 7, 8, 9, 10, 11, 12]
        P = {"objective": "regression", "num_leaves": 63, "learning_rate": 0.08, "min_data_in_leaf": 50,
             "feature_fraction": 0.7, "lambda_l2": 2.0, "force_col_wise": True, "verbose": -1, "num_threads": 22}
        pred = np.zeros((len(Ue), props.shape[1]))
        sd = np.zeros(props.shape[1])
        Xa, Ya = np.concatenate([r[2] for r in tr]), np.concatenate([r[3] for r in tr])
        if AUD:
            print(f"[fold={FOLD}] {len(Ya)} unlabelled half-phones of the training clips with pitch measured from 2.1.5's audio ({'USED for training' if AUD_TRAIN else 'not used'}), "
                  f"{len(Yae)} in the test clips to score on", flush=True)
        VOICED_F0 = "--voiced-f0" in sys.argv
        if VOICED_F0 and arg("--save", "") and FOLD < 0:
            Path(arg("--save", "")).mkdir(parents=True, exist_ok=True)
            (Path(arg("--save", "")) / "voiced_f0.flag").write_text("1\n")
        P_f0 = {**P, "num_leaves": 31, "learning_rate": 0.06, "min_data_in_leaf": 80,
                "lambda_l2": 5.0, "cat_smooth": 25.0, "cat_l2": 15.0}
        # --f0-params JSON: other settings for the three pitch models (--voiced-f0); --f0-stop N: early-stopping patience
        P_f0.update(json.loads(arg("--f0-params", "{}")))
        F0_STOP = int(arg("--f0-stop", 40))
        GRID = json.loads(arg("--f0-grid", "[]"))

        def follows(p_, y_):
            """how much of the real movement a prediction follows: correlation, slope (1 = all of it)"""
            return (float(np.corrcoef(p_, y_)[0, 1]), float(np.polyfit(y_ - y_.mean(), p_ - p_.mean(), 1)[0])) if len(y_) > 10 else (0.0, 0.0)
        # Build binned LightGBM datasets once and reuse via set_label() across properties (avoids 90+ redundant histogram scans)
        dtr_aud = dva_aud = None
        if AUD_TRAIN and len(Ya) and (not VOICED_F0 or not ONLY or ONLY > 3):
            y0_tr = np.concatenate([props[Ut[~v], 0], Ya[~va_aud, 0]])
            y0_va = np.concatenate([props[Ut[v], 0], Ya[va_aud, 0]])
            dtr_aud = lgb.Dataset(np.concatenate([Xt[~v], Xa[~va_aud]]), y0_tr, categorical_feature=cat_cols, free_raw_data=False).construct()
            dva_aud = lgb.Dataset(np.concatenate([Xt[v], Xa[va_aud]]), y0_va, categorical_feature=cat_cols, reference=dtr_aud, free_raw_data=False).construct()
        dtr_base = dva_base = None
        if not ONLY or ONLY > 4 or not (AUD_TRAIN and len(Ya)):
            dtr_base = lgb.Dataset(Xt[~v], props[Ut[~v], 0], categorical_feature=cat_cols, free_raw_data=False).construct()
            dva_base = lgb.Dataset(Xt[v], props[Ut[v], 0], categorical_feature=cat_cols, reference=dtr_base, free_raw_data=False).construct()
        for k in range(props.shape[1]):
            if ONLY and "--fast-only" in sys.argv and k >= ONLY:
                break
            y = props[Ut, k]
            if ONLY and k >= ONLY:
                m = lgb.Booster(model_file=f"{BASE}/{'fold%d_' % FOLD if FOLD >= 0 else ''}prop{k}.txt")
            elif VOICED_F0 and k < 3:
                mv_tr = (~v) & (y != 0.0)
                mv_va = v & (y != 0.0)
                if AUD_TRAIN and len(Ya):
                    ma_tr = (~va_aud) & (Ya[:, 3] > 0.5) & (Ya[:, k] != 0.0)
                    ma_va = va_aud & (Ya[:, 3] > 0.5) & (Ya[:, k] != 0.0)
                    X_tr_k = np.concatenate([Xt[mv_tr], Xa[ma_tr]])
                    y_tr_k = np.concatenate([y[mv_tr], Ya[ma_tr, k]])
                    X_va_k = np.concatenate([Xt[mv_va], Xa[ma_va]])
                    y_va_k = np.concatenate([y[mv_va], Ya[ma_va, k]])
                else:
                    X_tr_k, y_tr_k = Xt[mv_tr], y[mv_tr]
                    X_va_k, y_va_k = Xt[mv_va], y[mv_va]
                if GRID:
                    if k != 1:
                        continue
                    m_te = props[Ue, k] != 0.0
                    mx = v & (y != 0.0) & (np.arange(len(v)) >= n_clean)
                    for g in GRID:
                        g = dict(g)
                        nm, trees_g, stop_g = g.pop("name"), int(g.pop("trees", n_f0_trees)), int(g.pop("stop", F0_STOP))
                        dg = lgb.Dataset(X_tr_k, y_tr_k, categorical_feature=cat_cols, free_raw_data=False)
                        dv = lgb.Dataset(X_va_k, y_va_k, categorical_feature=cat_cols, reference=dg, free_raw_data=False)
                        m = lgb.train({**P_f0, **g}, dg, trees_g, valid_sets=[dv], callbacks=[lgb.early_stopping(stop_g, verbose=False)])
                        bi = getattr(m, "best_iteration", 0) or None
                        fc = follows(m.predict(Xe[m_te], num_iteration=bi), props[Ue[m_te], k])
                        fx = follows(m.predict(Xt[mx], num_iteration=bi), y[mx]) if mx.sum() > 10 else (0.0, 0.0)
                        fa = follows(m.predict(Xa[ma_va], num_iteration=bi), Ya[ma_va, k]) if AUD_TRAIN and len(Ya) and ma_va.sum() > 10 else (0.0, 0.0)
                        err = np.sqrt(np.mean((m.predict(Xe[m_te], num_iteration=bi) - props[Ue[m_te], k]) ** 2))
                        print(f"GRID {nm:22} {bi or trees_g:5d} trees (cap {trees_g}); follows real pitch (r, slope): clean test clips {fc[0]:.3f} {fc[1]:.2f}; "
                              f"archive units in the stopping clips {fx[0]:.3f} {fx[1]:.2f}; measured pitch in the stopping clips {fa[0]:.3f} {fa[1]:.2f}; "
                              f"error on clean test {err:.3f}", flush=True)
                    return
                d_tr_k = lgb.Dataset(X_tr_k, y_tr_k, categorical_feature=cat_cols, free_raw_data=False)
                d_va_k = lgb.Dataset(X_va_k, y_va_k, categorical_feature=cat_cols, reference=d_tr_k, free_raw_data=False)
                m = lgb.train(P_f0, d_tr_k, n_f0_trees, valid_sets=[d_va_k], callbacks=[lgb.early_stopping(F0_STOP, verbose=False)])
                bi = getattr(m, "best_iteration", 0) or None
                m_te = props[Ue, k] != 0.0
                fc = follows(m.predict(Xe[m_te], num_iteration=bi), props[Ue[m_te], k])
                mx = v & (y != 0.0) & (np.arange(len(v)) >= n_clean)
                fx = follows(m.predict(Xt[mx], num_iteration=bi), y[mx]) if mx.sum() > 10 else (0.0, 0.0)
                fa = follows(m.predict(Xa[ma_va], num_iteration=bi), Ya[ma_va, k]) if AUD_TRAIN and len(Ya) and ma_va.sum() > 10 else (0.0, 0.0)
                print(f"      {pnames[k]}: {bi or n_f0_trees} trees; follows real pitch (r, slope): clean test clips {fc[0]:.2f} {fc[1]:.2f}; "
                      f"archive units in the stopping clips {fx[0]:.2f} {fx[1]:.2f}; measured pitch in the stopping clips {fa[0]:.2f} {fa[1]:.2f}", flush=True)
            elif AUD_TRAIN and k < 4 and dtr_aud is not None:
                dtr_aud.set_label(np.concatenate([y[~v], Ya[~va_aud, k]]))
                dva_aud.set_label(np.concatenate([y[v], Ya[va_aud, k]]))
                m = lgb.train(P, dtr_aud, n_trees, valid_sets=[dva_aud], callbacks=[lgb.early_stopping(40, verbose=False)])
            else:
                dtr_base.set_label(y[~v])
                dva_base.set_label(y[v])
                m = lgb.train(P, dtr_base, n_trees, valid_sets=[dva_base], callbacks=[lgb.early_stopping(40, verbose=False)])
            best_it = getattr(m, "best_iteration", 0) or None
            if VOICED_F0 and k < 3:
                mv_va = v & (y != 0.0)
                sd[k] = max(float(np.sqrt(np.mean((m.predict(Xt[mv_va], num_iteration=best_it) - y[mv_va]) ** 2))), 1e-3)
            else:
                sd[k] = max(float(np.sqrt(np.mean((m.predict(Xt[v], num_iteration=best_it) - y[v]) ** 2))), 1e-3)
            pred[:, k] = m.predict(Xe, num_iteration=best_it)
            if AUD and k < 4 and len(Yae):
                pa = m.predict(Xae, num_iteration=best_it)
                if k == 3:
                    print(f"      unlabelled test half-phones: voiced or not predicted right at {100 * np.mean((pa > 0.5) == (Yae[:, 3] > 0.5)):.1f}%", flush=True)
                else:
                    # back to the voice's stored pitch steps (0.68 semitone each)
                    vz = (Yae[:, 3] > 0.5) & (Yae[:, k] != 0)
                    steps = np.abs(100 * 2 ** (pa[vz] / 12) - 100 * 2 ** (Yae[vz, k] / 12)) * 0.68
                    print(f"      unlabelled test half-phones, voiced ({int(vz.sum())}): |predicted - 2.1.5's audio| in semitones, median {np.median(steps):.2f}, "
                          f"mean {steps.mean():.2f}, worse than 3 semitones {100 * np.mean(steps > 3):.1f}%", flush=True)
            if arg("--save", ""):
                Path(arg("--save", "")).mkdir(parents=True, exist_ok=True)
                m.save_model(f"{arg('--save', '')}/{'fold%d_' % FOLD if FOLD >= 0 else ''}prop{k}.txt", num_iteration=best_it)
            if VOICED_F0 and k < 3:
                m_te_v = props[Ue, k] != 0.0
                err = pred[m_te_v, k] - props[Ue[m_te_v], k]
                sp_all = props[props[:, k] != 0.0, k].std()
            else:
                err = pred[:, k] - props[Ue, k]
                sp_all = props[:, k].std()
            print(f"   {pnames[k]:20} error on test {np.sqrt(np.mean(err ** 2)):.3f} (spread of the property over all units {sp_all:.3f})", flush=True)
        if FOLD >= 0 or "--no-rank-eval" in sys.argv or (ONLY and "--fast-only" in sys.argv):
            continue
        by_class = {int(c): np.flatnonzero(cls == c) for c in np.unique(cls)}
        new = np.array(is_new, bool)
        sets = {"pitch + length only": [0, 1, 2, 3, 4], "the 20 basic properties": list(range(20)), "all properties": list(range(props.shape[1]))}
        if props.shape[1] == 20:
            sets.pop("the 20 basic properties")
        for name, cols in sets.items():
            rank = np.zeros(len(Ue), np.int64)
            ncand = np.zeros(len(Ue), np.int64)
            for i, u in enumerate(Ue):
                cand = by_class[int(cls[u])]
                dist = (((props[cand][:, cols] - pred[i, cols]) / sd[cols]) ** 2).sum(1)
                rank[i] = int((dist < dist[cand == u][0]).sum())
                ncand[i] = len(cand)
            print(f"{name}: 2.1.5's unit is the NEAREST of all units of its sound ({int(np.median(ncand))} candidates at the median) at {100 * np.mean(rank == 0):.1f}% of "
                  f"test half-phones; among the nearest 3 {100 * np.mean(rank < 3):.1f}%, nearest 10 {100 * np.mean(rank < 10):.1f}%, nearest 50 {100 * np.mean(rank < 50):.1f}%", flush=True)
            if len(new) == len(rank):
                print(f"      word context seen in the clean training clips ({100 * np.mean(~new):.1f}% of test half-phones): nearest {100 * np.mean(rank[~new] == 0):.1f}%, "
                      f"nearest 10 {100 * np.mean(rank[~new] < 10):.1f}%;   context NEW ({100 * np.mean(new):.1f}%): nearest {100 * np.mean(rank[new] == 0):.1f}%, "
                      f"nearest 10 {100 * np.mean(rank[new] < 10):.1f}%", flush=True)


if __name__ == "__main__":
    main()
