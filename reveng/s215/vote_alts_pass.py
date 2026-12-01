"""Fast --alts reduced-vowel pass for both clean training clips and top recurring archive contexts.

Only widens COMPAT_PHONES ({ix, ih, ax}) matching runtime s215 v2 compatibility, and marks uncensored
positions ("alts": 1 / "alts_decoded": true) so tom_chain.py never learns censoring bias from clips
originally decoded without --alts.

Subcommands:
  1) clean_shard SRC_DENSE FE_DIR WAYBACK_DIR WORK_DIR [--n-alts 240] [--shard I/N]
  2) clean_merge SRC_DENSE FE_DIR WORK_DIR OUT_DENSE [--n-alts 240]
  3) arch_plan   SRC_VOTE FE_DIR OUT_VOTE [--top-contexts 280] [--cap 36]
  4) arch_shard  OUT_VOTE FE_DIR FA_DIR [--shard I/N]
  5) arch_dense  SRC_VOTE OUT_VOTE FE_DIR FA_DIR OUT_DENSE [--min-share 0.005]
"""
import json
import os
import re
import shutil
import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np
import soundfile as sf

from break_forms import parse
from compat_sounds import COMPAT_PHONES
from run_verify import arg, expected_starts
from tom_choice import SPLIT, fe_struct
from vote_tally import test_ctx, test_rec, winners as tally_winners


VOWEL_TRADES = {
    "ix": ("ih", "ax"),
    "ih": ("ix",),
    "ax": ("ix",),
}


def widen_compat(ph, labels, labs):
    out = []
    for q, ls in enumerate(labels):
        extra = [x for x in VOWEL_TRADES.get(ph[q // 2], ()) if x in labs and x not in ls]
        out.append(list(ls) + extra)
    return out


def bad_fa_mask(vo, labels_v, cls):
    """Flag extreme forced-alignment duration errors in unpruned rebuilt voices (e.g. a 380ms '/ay/' misaligned as
    reduced 'ih' in CrysMara's recording 255) so single-word archive decoding cannot match them across word boundaries."""
    n = vo.n
    dur = vo.dur_like[:n].astype(np.float64)
    med = {int(c): float(np.median(dur[cls[:n] == c])) for c in np.unique(cls[:n])}
    bad = np.zeros(n, dtype=bool)
    for c, md in med.items():
        ph = labels_v[c // 2] if 0 <= (c // 2) < len(labels_v) else ""
        if not ph or ph == "pau":
            continue
        m = cls[:n] == c
        if ph in ("ix", "ax"):
            bad |= m & (dur > 75.0)
        elif ph == "ih":
            bad |= m & (dur > 95.0)
        else:
            bad |= m & (dur > max(140.0, 3.8 * md))
    return bad


def filter_single_word_winners(win_d, names_map, nh_map, bad_fa):
    """Single-word decoding has no next-word phone constraint on the final phone (h >= nh - 2) when next_w != '$',
    allowing long units to overrun into the following word. Keep strictly interior half-phones on non-phrase-final words."""
    out = {}
    for (c, h), v in win_d.items():
        u = int(v[0])
        if 0 <= u < len(bad_fa) and bad_fa[u]:
            continue
        nh = nh_map[c]
        next_w = names_map[c].split("|")[2]
        hi = nh - 2 if next_w == "$" else nh - 3
        if 2 <= h <= hi:
            out[(c, h)] = v
    return out


def slice_obs(obs, starts_a, b_sec):
    """Slice a local audio window around [a, b_sec] with a tight +100ms right margin so single-word decoding cannot
    overrun into the following word's audio."""
    s_lo = max(0, int(starts_a[0]) - 2400)
    s_hi = min(len(obs), max(int(starts_a[-1]) + 640, int(b_sec * 8000) + 800))
    return np.ascontiguousarray(obs[s_lo:s_hi]), starts_a - s_lo


def make_shortlist_pruner(W, top_k=36):
    """Build a cached .vin-shortlist + GPU W.frame_sums pruner (~25x faster than full-inventory W.evidence_sums on
    large voices like CrysMara's 390k units, while keeping only runtime-eligible ccos/short_alt/continuation units)."""
    sys.path.insert(0, "/home/wags/Documents/Speechify/reveng/spfy4/tools/voicebuild")
    import vb_vin as V
    from ccos_cmp import load as load_vin
    from ccos_file import runtime
    from compat_sounds import K_ALT_DEFAULT, build_compat
    from prsl_audit import own_keys
    from rank_fit import Voice
    from tom_choice import VD

    vo = Voice(VD)
    n = vo.n
    vin_p = next(VD.glob("*.vin"))
    labels_v, raw = load_vin(vin_p)
    T = runtime(raw)
    nl = len(labels_v)
    id_of = {nm: i for i, nm in enumerate(labels_v) if nm}
    _, half = own_keys(vo)
    cls = vo.phone_center * 2 + np.where(half >= 0, half, 1)
    compat, short_alt = build_compat(labels_v, cls)
    n_cls = compat.shape[0]
    valid_audio = (W.ST[:n] >= 0) & (W.DU[:n] >= 40) & (W.DU[:n] <= 4000) & ~bad_fa_mask(vo, labels_v, cls)
    by_class = {int(c): np.flatnonzero((cls == c) & valid_audio) for c in np.unique(cls)}
    same_prev = np.r_[False, vo.file_idx[1:] == vo.file_idx[:-1]]
    cont = same_prev & (vo.flag_b != 0)
    r_vin = V.Riff(V.read_encoded(vin_p))
    ver, data = V.unit_version(r_vin)
    stride = V.UNIT_LAYOUT[ver]["size"]
    off = {name: o for name, o, _ in V.UNIT_FIELDS[ver]}["phone_ctx"]
    ctx = np.frombuffer(data, np.uint8, n * stride).reshape(n, stride)[:, off:off + 4].astype(np.int64)
    sl_cache = {}

    def rank_class(c, tl, cap):
        u = by_class.get(c)
        if u is None or not len(u):
            return np.zeros(0, np.int64)
        h_ = c & 1
        tb = T[h_ * nl + c // 2]
        tot = np.zeros(len(u), np.float32)
        for k_ in range(4):
            tk = tl[k_]
            if tk < 0 or tk * 2 >= n_cls:
                continue
            cu = ctx[u, k_]
            ok_cu = (cu >= 0) & (cu < nl) & (cu * 2 < n_cls)
            cu_safe = np.where(ok_cu, cu * 2, 0)
            eff = np.where(ok_cu & (cu != tk) & (compat[tk * 2, cu_safe] != 0), cu, tk)
            tot = tot + np.where(cu < nl, tb[k_, eff, np.minimum(cu, nl - 1)], 0.0)
        return u if len(u) <= cap else u[np.argsort(tot, kind="stable")[:cap]]

    def get_pools(phs, prev_phs=(), next_phs=()):
        ck = (tuple(prev_phs[-2:]), tuple(phs), tuple(next_phs[:2]))
        if ck in sl_cache:
            return sl_cache[ck]
        if any(p not in id_of for p in phs):
            return None
        m_slots = 2 * len(phs)
        cands, meta = [], []
        full = list(ck[0]) + list(ck[1]) + list(ck[2])
        off_p = len(ck[0])
        for pi, pnm in enumerate(phs):
            c_base = id_of[pnm]
            fp = off_p + pi
            tl = [id_of.get(full[fp + d], -1) if 0 <= fp + d < len(full) else -1 for d in (-2, -1, 1, 2)]
            for h in (0, 1):
                c = c_base * 2 + h
                meta.append(c)
                sc = rank_class(c, tl, 300)
                for ac in short_alt[c]:
                    if ac >= 0 and ac != c:
                        sc = np.union1d(sc, rank_class(int(ac), tl, K_ALT_DEFAULT))
                cands.append(sc)
        for k in range(1, m_slots):
            nx = cands[k - 1] + 1
            nx = nx[nx < n]
            nx = nx[valid_audio[nx] & (compat[meta[k], cls[nx]] != 0) & cont[nx]]
            if len(nx):
                cands[k] = np.union1d(cands[k], nx)
        for k in range(m_slots - 2, -1, -1):
            nx = cands[k + 1]
            nx = nx[(nx > 0) & cont[nx]]
            pv = nx - 1
            pv = pv[valid_audio[pv] & (compat[meta[k], cls[pv]] != 0)]
            if len(pv):
                cands[k] = np.union1d(cands[k], pv)
        res = ([np.asarray(c, np.int64) for c in cands], [set(c.tolist()) for c in cands])
        if len(sl_cache) < 2048:
            sl_cache[ck] = res
        return res

    def prune_word(obs, starts_a, phs, prev_phs=(), next_phs=(), sgn=None):
        gp = get_pools(phs, prev_phs, next_phs)
        if gp is None or any(len(p) == 0 for p in gp[0]):
            return None, 1.0
        pools_arr, kept_sets = gp
        if sgn is None:
            fp = W.frame_sums(obs, starts_a[:1], pools_arr[:1], 1.0, W.WK)[0]
            fn = W.frame_sums(obs, starts_a[:1], pools_arr[:1], -1.0, W.WK)[0]
            sgn = 1.0 if float(fp.max()) >= float(fn.max()) else -1.0
        fsums = W.frame_sums(obs, starts_a, pools_arr, sgn, W.WK)
        pruned = [set(pl[np.argsort(-fs)[:top_k]].tolist()) for pl, fs in zip(pools_arr, fsums)]
        m_s = len(pruned)
        for k_i in range(m_s - 1, 0, -1):
            pruned[k_i - 1] |= {u - 1 for u in pruned[k_i] if cont[u] and (u - 1) in kept_sets[k_i - 1]}
        for k_i in range(1, m_s):
            pruned[k_i] |= {u + 1 for u in pruned[k_i - 1] if (u + 1) < n and cont[u + 1] and (u + 1) in kept_sets[k_i]}
        return [sorted(s_) for s_ in pruned], sgn

    return prune_word


def clean_stems(src_dense, fe_dir):
    rng = np.random.default_rng(1)
    stems = sorted(p.stem for p in Path(src_dense).glob("*.json") if (Path(fe_dir) / f"{p.stem}.fe").exists())
    return rng.permutation(stems).tolist()


def cmd_clean_shard():
    src_dense, fe_dir, wb_dir, work_dir = (Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]), Path(sys.argv[5]))
    n_alts = int(arg("--n-alts", 240))
    si, sn = (int(v) for v in arg("--shard", "0/1").split("/"))
    os.environ["MTCUF_WAYBACK"] = str(wb_dir)
    os.environ["MTCUF_MODE"] = "frame"
    sys.path.insert(0, "/home/wags/Documents/mtcuf/tools")
    import wb_dense as WD
    import wb_tile as W
    from wb_tile import M

    W.WAYBACK = wb_dir
    W.MODE = "frame"
    W.FRAME_THREADS = int(arg("--threads", 4))
    work_dir.mkdir(parents=True, exist_ok=True)
    M.lib()
    M.set_threads(W.FRAME_THREADS)
    prune_word = make_shortlist_pruner(W, top_k=36)
    stems = clean_stems(src_dense, fe_dir)[:n_alts]
    out_updates = {}
    t0 = time.time()
    n_words = n_trades = 0
    for idx, stem in enumerate(stems):
        if idx % sn != si:
            continue
        if not (wb_dir / f"{stem}.TextGrid").exists() or not (wb_dir / f"{stem}.wav").exists():
            continue
        d = json.loads((src_dense / f"{stem}.json").read_text())
        lab = {(q["p"], q["h"]): (q["unit"], q["conf"]) for q in d["positions"]}
        fw, _ = WD.fe_words(fe_dir / f"{stem}.fe")
        try:
            words, _ = W.tg_tiers(stem)
        except OSError:
            continue
        f2g = {a: b for ch in WD.chunks(fw, words) for a, b in ch}
        todo = []
        for i, (_, ph, _, p0) in enumerate(fw):
            if i not in f2g or not any(p in VOWEL_TRADES for p in ph):
                continue
            if any(lab.get((p0 + k, h), (-1, 0.0))[1] < 1.0 for k, p in enumerate(ph) if p in VOWEL_TRADES for h in (0, 1)):
                todo.append((i, ph, p0))
        upd = {}
        if todo:
            x, _ = sf.read(wb_dir / f"{stem}.wav", dtype="float32")
            obs = M.bandpass(x if x.ndim == 1 else x.mean(axis=1))
            sgn_clip = None
            for i, ph, p0 in todo:
                a, b = words[f2g[i]][1], words[f2g[i]][2]
                if b - a < 0.03 or b - a > 1.5 or a < 0.06 or b * 8000 + 4000 > len(obs):
                    continue
                labels, starts = WD.word_positions(ph, a, b, [])
                obs_w, starts_a = slice_obs(obs, np.asarray(starts, np.int64), b)
                labels_w = widen_compat(ph, labels, W.LABS)
                prev_ph = fw[i - 1][1] if i > 0 else ()
                next_ph = fw[i + 1][1] if i + 1 < len(fw) else ()
                try:
                    kept_w, sgn_clip = prune_word(obs_w, starts_a, ph, prev_ph, next_ph, sgn_clip)
                    if kept_w is None:
                        continue
                    r1 = W.decode_obs(obs_w, labels_w, starts_a, [0] * len(labels_w), kept=kept_w, sgn=sgn_clip)
                except RuntimeError:
                    continue
                if r1 is None:
                    continue
                n_words += 1
                for h, pos in enumerate(r1["positions"]):
                    p_idx, h_idx = p0 + h // 2, h % 2
                    old_u, old_c = lab.get((p_idx, h_idx), (-1, 0.0))
                    new_u, new_c = int(pos["unit"]), float(pos["conf"])
                    if old_c < 1.0 and new_c >= 1.1 and new_u >= 0:
                        upd[f"{p_idx}:{h_idx}"] = [new_u, round(new_c, 3)]
                        if W.LABS[W.LAB[new_u]] != ph[h // 2]:
                            n_trades += 1
        out_updates[stem] = upd
        if (len(out_updates) % 10) == 0:
            print(f"[clean shard {si}/{sn}] {len(out_updates)} clips, {n_words} words, {n_trades} cross-sound fills ({time.time() - t0:.0f}s)", flush=True)
    (work_dir / f"clean_{si}.json").write_text(json.dumps(out_updates))
    print(f"[clean shard {si}/{sn}] DONE: {len(out_updates)} clips, {n_words} words, {n_trades} cross-sound fills ({time.time() - t0:.0f}s)", flush=True)


def cmd_clean_merge():
    src_dense, fe_dir, work_dir, out_dense = (Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]), Path(sys.argv[5]))
    out_dense.mkdir(parents=True, exist_ok=True)
    merged = {}
    for f in sorted(work_dir.glob("clean_*.json")):
        merged.update(json.loads(f.read_text()))
    n_copied = n_alts_clips = n_upd = 0
    for p in sorted(src_dense.glob("*.json")):
        stem = p.stem
        if stem in merged:
            d = json.loads(p.read_text())
            upd = merged[stem]
            d["alts_decoded"] = True
            for q in d["positions"]:
                key = f"{q['p']}:{q['h']}"
                if key in upd:
                    q["unit"], q["conf"] = int(upd[key][0]), float(upd[key][1])
                    n_upd += 1
            (out_dense / p.name).write_text(json.dumps(d))
            n_alts_clips += 1
        else:
            shutil.copy2(p, out_dense / p.name)
        n_copied += 1
    print(f"clean_merge: {n_copied} clips written to {out_dense} ({n_alts_clips} alts_decoded clips, {n_upd} newly filled half-phones)", flush=True)


def cmd_arch_plan():
    src_vote, fe_dir, out_vote = Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4])
    top_n = int(arg("--top-contexts", 280))
    cap = int(arg("--cap", 36))
    out_vote.mkdir(parents=True, exist_ok=True)
    (out_vote / "reads").mkdir(parents=True, exist_ok=True)
    ctxs = json.loads((src_vote / "contexts.json").read_text())
    win = json.loads((src_vote / "winners.json").read_text()) if (src_vote / "winners.json").exists() else {}
    id2k = {v: k for k, v in ctxs.items()}

    occ = Counter()
    for f in sorted((src_vote / "reads").glob("*.npy")):
        r = np.load(f)
        if not len(r):
            continue
        seen = set()
        for c, p0 in r[:, :2].tolist():
            if (c, p0) not in seen:
                seen.add((c, p0))
                occ[c] += 1

    compat_set = set(VOWEL_TRADES)
    unwon = []
    must_re = re.compile(r"(\|lowest\||\|national\||^weather\|service\||^service\|in\||^\^\|the\|national\|)")
    must_cids = set()
    for cid, k in id2k.items():
        phs = k.split("|")[3].split()
        if not compat_set.intersection(phs):
            continue
        if must_re.search(k):
            must_cids.add(cid)
        w = win.get(k, {})
        if any(str(2 * pi + h) not in w or w[str(2 * pi + h)][1] < 0.5 * w[str(2 * pi + h)][3]
               for pi, ph in enumerate(phs) if ph in compat_set for h in (0, 1)):
            unwon.append((occ[cid], cid, k))
    unwon.sort(reverse=True)
    chosen_cids = {cid for _, cid, _ in unwon[:top_n]} | must_cids
    chosen_keys = {id2k[cid]: cid for cid in chosen_cids}

    sys.path.insert(0, "/home/wags/Documents/mtcuf/tools")
    import wb_dense as WD
    from vote_decode import keys_of

    inst = {}
    for p in sorted(fe_dir.glob("*.fe")):
        fw, _ = WD.fe_words(p)
        rec = p.stem.rsplit("_", 1)[0]
        for i, (k, (w, ph, _, _)) in enumerate(zip(keys_of(fw), fw)):
            if k in chosen_keys and w and ph:
                inst.setdefault(k, {}).setdefault(rec, []).append((p.stem, i))

    plan = {}
    n_dec = 0
    for k, recs in inst.items():
        lists = [recs[r] for r in sorted(recs)]
        take, depth = [], 0
        # Use higher cap (48) on key warning phrases like lowest / national / service
        k_cap = 48 if must_re.search(k) else cap
        while len(take) < k_cap and any(depth < len(v) for v in lists):
            take += [v[depth] for v in lists if depth < len(v)]
            depth += 1
        for stem, i in take[:k_cap]:
            plan.setdefault(stem, []).append(i)
        n_dec += min(len(take), k_cap)

    (out_vote / "contexts.json").write_text(json.dumps(ctxs))
    (out_vote / "chosen_cids.json").write_text(json.dumps(sorted(chosen_cids)))
    (out_vote / "plan_alts.json").write_text(json.dumps(plan))
    print(f"arch_plan: selected {len(chosen_cids)} recurring {sorted(compat_set)} contexts -> {n_dec} word instances across {len(plan)} clips", flush=True)


def cmd_arch_shard():
    out_vote, fe_dir, fa_dir = Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4])
    si, sn = (int(v) for v in arg("--shard", "0/1").split("/"))
    shift = float(os.environ.get("RUN_SHIFT_MS", -36)) / 1000.0
    os.environ["MTCUF_WAYBACK"] = str(fa_dir)
    os.environ["MTCUF_MODE"] = "frame"
    sys.path.insert(0, "/home/wags/Documents/mtcuf/tools")
    import wb_dense as WD
    import wb_tile as W
    from wb_tile import M
    from vote_decode import keys_of

    W.WAYBACK = fa_dir
    W.MODE = "frame"
    W.FRAME_THREADS = int(arg("--threads", 4))
    ctxs = json.loads((out_vote / "contexts.json").read_text())
    plan = json.loads((out_vote / "plan_alts.json").read_text())
    stems = sorted(plan.keys())
    M.lib()
    M.set_threads(W.FRAME_THREADS)
    prune_word = make_shortlist_pruner(W, top_k=36)
    t0 = time.time()
    n_words = 0
    for idx, stem in enumerate(stems):
        if idx % sn != si:
            continue
        dst = out_vote / "reads" / f"{stem}.npy"
        if dst.exists():
            continue
        if not (fa_dir / f"{stem}.TextGrid").exists() or not (fa_dir / f"{stem}.wav").exists():
            continue
        fw, _ = WD.fe_words(fe_dir / f"{stem}.fe")
        try:
            words, _ = W.tg_tiers(stem)
        except OSError:
            continue
        keys = keys_of(fw)
        f2g = {a: b for ch in WD.chunks(fw, words) for a, b in ch}
        todo = [i for i in plan[stem] if i in f2g and keys[i] in ctxs]
        rows = []
        if todo:
            x, _ = sf.read(fa_dir / f"{stem}.wav", dtype="float32")
            obs = M.bandpass(x if x.ndim == 1 else x.mean(axis=1))
            sgn_clip = None
            for i in todo:
                _, ph, _, p0 = fw[i]
                a, b = words[f2g[i]][1] + shift, words[f2g[i]][2] + shift
                if b - a < 0.03 or b - a > 1.5 or a < 0.06 or b * 8000 + 4000 > len(obs):
                    continue
                labels, starts = WD.word_positions(ph, a, b, [])
                obs_w, starts_a = slice_obs(obs, np.asarray(starts, np.int64), b)
                labels_w = widen_compat(ph, labels, W.LABS)
                prev_ph = fw[i - 1][1] if i > 0 else ()
                next_ph = fw[i + 1][1] if i + 1 < len(fw) else ()
                try:
                    kept_w, sgn_clip = prune_word(obs_w, starts_a, ph, prev_ph, next_ph, sgn_clip)
                    if kept_w is None:
                        continue
                    r = W.decode_obs(obs_w, labels_w, starts_a, [0] * len(labels_w), kept=kept_w, sgn=sgn_clip)
                except RuntimeError:
                    continue
                if r is None:
                    continue
                n_words += 1
                cid = ctxs[keys[i]]
                rows += [(cid, p0, h, int(p["unit"]), int(round(1000 * float(p["conf"])))) for h, p in enumerate(r["positions"])]
        np.save(dst, np.array(rows, np.int64).reshape(-1, 5))
        if (idx // sn + 1) % 50 == 0:
            print(f"[arch shard {si}/{sn}] {idx // sn + 1}/{len(stems) // sn + 1} clips, {n_words} words ({time.time() - t0:.0f}s)", flush=True)
    print(f"[arch shard {si}/{sn}] DONE: {n_words} words ({time.time() - t0:.0f}s)", flush=True)


def cmd_arch_dense():
    src_vote, out_vote, fe_dir, fa_dir, out_dense = (Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]), Path(sys.argv[5]), Path(sys.argv[6]))
    sys.path.insert(0, "/home/wags/Documents/mtcuf/tools")
    import wb_tile as W
    W.WAYBACK = fa_dir
    mn = float(arg("--min-share", 0.005))
    out_dense.mkdir(parents=True, exist_ok=True)
    ctxs = json.loads((src_vote / "contexts.json").read_text())
    names = {i: k for k, i in ctxs.items()}
    chosen_cids = set(json.loads((out_vote / "chosen_cids.json").read_text()))

    # Tally non-chosen contexts from src_vote (default Tom: minv=8, ratio=3.0, share=0.30; --inner-base: inner half-phones 5/2.5/0.45)
    votes_base, recs_base = {}, {}
    votes_chosen_base, recs_chosen_base = {}, {}
    src_reads = {}
    for f in sorted((src_vote / "reads").glob("*.npy")):
        r = np.load(f)
        if not len(r):
            continue
        src_reads[f.stem] = r
        rec = f.stem.rsplit("_", 1)[0]
        for c, p0, h, u, cf in r.tolist():
            if u >= 0:
                if c not in chosen_cids:
                    votes_base.setdefault((c, h), Counter())[u] += 1
                    recs_base.setdefault(((c, h), u), set()).add(rec)
                else:
                    votes_chosen_base.setdefault((c, h), Counter())[u] += 1
                    recs_chosen_base.setdefault(((c, h), u), set()).add(rec)
    from ccos_cmp import load as load_vin
    from prsl_audit import own_keys
    from rank_fit import Voice
    from tom_choice import VD
    vo_d = Voice(VD)
    labels_vd, _ = load_vin(next(VD.glob("*.vin")))
    _, half_d = own_keys(vo_d)
    cls_d = vo_d.phone_center * 2 + np.where(half_d >= 0, half_d, 1)
    bad_fa_d = bad_fa_mask(vo_d, labels_vd, cls_d)
    same_prev_d = np.r_[False, vo_d.file_idx[1:] == vo_d.file_idx[:-1]]
    cont_d = same_prev_d & (vo_d.flag_b != 0)

    nh_map = {cid: 2 * len(k.split("|")[3].split()) for k, cid in ctxs.items()}
    if "--inner-base" in sys.argv:
        win_base = filter_single_word_winners(tally_winners(votes_base, recs_base, 5, 2.5, 0.45, nh_map), names, nh_map, bad_fa_d)
    else:
        win_base = filter_single_word_winners(tally_winners(votes_base, recs_base, 8, 3.0, 0.30, nh_map), names, nh_map, bad_fa_d)
    win_chosen_inner = filter_single_word_winners(tally_winners(votes_chosen_base, recs_chosen_base, 6, 2.8, 0.45, nh_map), names, nh_map, bad_fa_d)

    # Tally chosen --alts contexts from out_vote (require confident frame decode cf >= 800, minv=6, ratio=2.8, share=0.28, inner half-phones)
    votes_alt, recs_alt = {}, {}
    for f in sorted((out_vote / "reads").glob("*.npy")):
        r = np.load(f)
        if not len(r):
            continue
        rec = f.stem.rsplit("_", 1)[0]
        for c, p0, h, u, cf in r.tolist():
            if u >= 0 and c in chosen_cids and cf >= 800 and not bad_fa_d[u]:
                votes_alt.setdefault((c, h), Counter())[u] += 1
                recs_alt.setdefault(((c, h), u), set()).add(rec)
    win_alt = filter_single_word_winners(tally_winners(votes_alt, recs_alt, 6, 2.8, 0.28, nh_map), names, nh_map, bad_fa_d)
    win = dict(win_base)
    for k, v in win_alt.items():
        win[k] = v
    for (c, h), v in win_chosen_inner.items():
        phs_c = names[c].split("|")[3].split()
        if (c, h) not in win and h // 2 < len(phs_c) and phs_c[h // 2] not in COMPAT_PHONES:
            win[(c, h)] = v
    pool_f = out_vote / "pooled_winners.json"
    n_pooled = 0
    if pool_f.exists():
        pw = json.loads(pool_f.read_text())
        for k_nm, slots_d in pw.items():
            cid = ctxs.get(k_nm)
            if cid is None:
                continue
            prev_w = k_nm.split("|")[0]
            for h_str, w_val in slots_d.items():
                h_i, u_i = int(h_str), int(w_val[0])
                if 0 <= u_i < len(bad_fa_d) and bad_fa_d[u_i]:
                    continue
                # vote_tally.py word-onset rule: single-word decode at h=0 cannot see cross-word continuation from prev_w,
                # so only accept h=0 when u_i is a recording start (not cont[u_i]) or after pause (prev_w == '^')
                if h_i == 0 and prev_w != "^" and 0 <= u_i < len(cont_d) and cont_d[u_i]:
                    continue
                key_ch = (cid, h_i)
                if key_ch not in win:
                    win[key_ch] = tuple(w_val)
                    n_pooled += 1

    tab = {}
    for (c, h), w in win.items():
        tab.setdefault(names[c], {})[str(h)] = list(w)
    (out_vote / "winners.json").write_text(json.dumps(tab, indent=0))
    print(f"arch_dense: {len(win_base)} base + {len(win_alt)} --alts + {n_pooled} pooled-path = {len(win)} total winners", flush=True)

    split_holdout = (src_vote / "test_key.json").exists()
    n_clips = n_lab = n_alts_lab = 0
    for stem, r in sorted(src_reads.items()):
        if split_holdout and test_rec(stem):
            continue
        if not (fe_dir / f"{stem}.fe").exists():
            continue
        _, p_cnt = parse(fe_dir / f"{stem}.fe")
        n_slots = 2 * p_cnt
        lab = {}
        alts_slot = set()
        for c, p0, h, u, cf in r.tolist():
            if split_holdout and test_ctx(names[c]):
                continue
            s = 2 * p0 + h
            if c in chosen_cids:
                alts_slot.add(s)
            w = win.get((c, h))
            if w is not None:
                lab[s] = w[0]
        if len(lab) < mn * max(n_slots, 1) or not lab:
            continue
        try:
            n_ph = len(fe_struct(fe_dir / f"{stem}.fe"))
            exp = expected_starts(stem, fe_dir)
        except (OSError, ValueError):
            continue
        if 2 * n_ph != n_slots:
            continue
        pos = []
        for s in range(2 * n_ph):
            if s not in exp:
                continue
            u = lab.get(s, -1)
            pos.append({
                "p": s // 2,
                "h": s % 2,
                "unit": int(u),
                "conf": 4.5 if u >= 0 else 0.0,
                "chunk": int(exp[s][1]),
                **({"alts": 1} if s in alts_slot else {}),
            })
        if not any(q["unit"] >= 0 for q in pos):
            continue
        (out_dense / f"{stem}.json").write_text(json.dumps({"stem": stem, "n_phones": n_ph, "positions": pos}))
        n_clips += 1
        n_lab += sum(q["unit"] >= 0 for q in pos)
        n_alts_lab += sum(q["unit"] >= 0 and q.get("alts") == 1 for q in pos)
    print(f"arch_dense: {n_clips} clips written to {out_dense}, {n_lab} labelled half-phones ({n_alts_lab} in --alts contexts)", flush=True)


def cmd_arch_pool():
    """Pooled forced-path voting (vote_pool.py:4) over .vin-shortlisted multi-unit runs for recurring content words
    whose single-clip MP3 reads split across reduced vowels/fricatives. Only fills unlabelled slots; never overwrites
    existing count-voted winners."""
    src_vote, out_vote, fe_dir, fa_dir = (Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]), Path(sys.argv[5]))
    min_occ = int(arg("--min-occ", 120))
    min_ph = int(arg("--min-phones", 4))
    t_min = float(arg("--t-min", 4.0))
    shift = float(os.environ.get("RUN_SHIFT_MS", -36)) / 1000.0

    os.environ["MTCUF_WAYBACK"] = str(fa_dir)
    os.environ["MTCUF_MODE"] = "frame"
    sys.path.insert(0, "/home/wags/Documents/mtcuf/tools")
    sys.path.insert(0, "/home/wags/Documents/Speechify/reveng/spfy4/tools/voicebuild")
    import vb_vin as V
    import wb_dense as WD
    import wb_tile as W
    from wb_tile import M
    from ccos_cmp import load as load_vin
    from ccos_file import runtime
    from compat_sounds import K_ALT_DEFAULT, build_compat
    from prsl_audit import own_keys
    from rank_fit import Voice
    from tom_choice import VD
    from vote_pool import instances

    W.WAYBACK = fa_dir
    W.MODE = "frame"
    W.FRAME_THREADS = int(arg("--threads", 12))
    M.lib()
    M.set_threads(W.FRAME_THREADS)

    vo = Voice(VD)
    n = vo.n
    vin_p = next(VD.glob("*.vin"))
    labels_v, raw = load_vin(vin_p)
    T = runtime(raw)
    nl = len(labels_v)
    id_of = {nm: i for i, nm in enumerate(labels_v) if nm}
    _, half = own_keys(vo)
    cls = vo.phone_center * 2 + np.where(half >= 0, half, 1)
    compat, short_alt = build_compat(labels_v, cls)
    n_cls = compat.shape[0]
    valid_audio = (W.ST[:n] >= 0) & (W.DU[:n] >= 40) & (W.DU[:n] <= 4000) & ~bad_fa_mask(vo, labels_v, cls)
    by_class = {int(c): np.flatnonzero((cls == c) & valid_audio) for c in np.unique(cls)}
    same_prev = np.r_[False, vo.file_idx[1:] == vo.file_idx[:-1]]
    cont = same_prev & (vo.flag_b != 0)
    r_vin = V.Riff(V.read_encoded(vin_p))
    ver, data = V.unit_version(r_vin)
    stride = V.UNIT_LAYOUT[ver]["size"]
    off = {name: o for name, o, _ in V.UNIT_FIELDS[ver]}["phone_ctx"]
    ctx = np.frombuffer(data, np.uint8, n * stride).reshape(n, stride)[:, off:off + 4].astype(np.int64)

    def rank_class(c, tl, cap):
        u = by_class.get(c)
        if u is None or not len(u):
            return np.zeros(0, np.int64)
        h_ = c & 1
        tb = T[h_ * nl + c // 2]
        tot = np.zeros(len(u), np.float32)
        for k_ in range(4):
            tk = tl[k_]
            if tk < 0 or tk * 2 >= n_cls:
                continue
            cu = ctx[u, k_]
            ok_cu = (cu >= 0) & (cu < nl) & (cu * 2 < n_cls)
            cu_safe = np.where(ok_cu, cu * 2, 0)
            eff = np.where(ok_cu & (cu != tk) & (compat[tk * 2, cu_safe] != 0), cu, tk)
            tot = tot + np.where(cu < nl, tb[k_, eff, np.minimum(cu, nl - 1)], 0.0)
        return u if len(u) <= cap else u[np.argsort(tot, kind="stable")[:cap]]

    def ctx_shortlist(phs, prev_phs=(), next_phs=()):
        m_slots = 2 * len(phs)
        cands, meta = [], []
        full = list(prev_phs[-2:]) + list(phs) + list(next_phs[:2])
        off_p = len(prev_phs[-2:])
        for pi, pnm in enumerate(phs):
            c_base = id_of[pnm]
            fp = off_p + pi
            tl = [id_of.get(full[fp + d], -1) if 0 <= fp + d < len(full) else -1 for d in (-2, -1, 1, 2)]
            for h in (0, 1):
                c = c_base * 2 + h
                meta.append(c)
                sc = rank_class(c, tl, 300)
                for ac in short_alt[c]:
                    if ac >= 0 and ac != c:
                        sc = np.union1d(sc, rank_class(int(ac), tl, K_ALT_DEFAULT))
                cands.append(sc)
        for k in range(1, m_slots):
            nx = cands[k - 1] + 1
            nx = nx[nx < n]
            nx = nx[valid_audio[nx] & (compat[meta[k], cls[nx]] != 0) & cont[nx]]
            if len(nx):
                cands[k] = np.union1d(cands[k], nx)
        for k in range(m_slots - 2, -1, -1):
            nx = cands[k + 1]
            nx = nx[(nx > 0) & cont[nx]]
            pv = nx - 1
            pv = pv[valid_audio[pv] & (compat[meta[k], cls[pv]] != 0)]
            if len(pv):
                cands[k] = np.union1d(cands[k], pv)
        return [np.asarray(c, np.int64) for c in cands], [set(c.tolist()) for c in cands]

    ctxs = json.loads((src_vote / "contexts.json").read_text())
    names = {v: k for k, v in ctxs.items()}
    chosen_cids = set(json.loads((out_vote / "chosen_cids.json").read_text()))

    # Tally current --alts count-vote winners (strictly interior non-overrun slots) so we respect them
    bad_fa_p = bad_fa_mask(vo, labels_v, cls)
    nh_p = {cid: 2 * len(k.split("|")[3].split()) for k, cid in ctxs.items()}
    votes_alt, recs_alt = {}, {}
    for f in sorted((out_vote / "reads").glob("*.npy")):
        r = np.load(f)
        if not len(r):
            continue
        rec = f.stem.rsplit("_", 1)[0]
        for c, p0, h, u, cf in r.tolist():
            if u >= 0 and c in chosen_cids and cf >= 800 and not bad_fa_p[u]:
                votes_alt.setdefault((c, h), Counter())[u] += 1
                recs_alt.setdefault(((c, h), u), set()).add(rec)
    win_alt = filter_single_word_winners(tally_winners(votes_alt, recs_alt, 6, 2.8, 0.28, nh_p), names, nh_p, bad_fa_p)

    occ = Counter()
    vc_base, rc_base = {}, {}
    for f in sorted((src_vote / "reads").glob("*.npy")):
        r = np.load(f)
        if len(r):
            rec = f.stem.rsplit("_", 1)[0]
            for c, p0 in set(map(tuple, r[:, :2].tolist())):
                if c in chosen_cids:
                    occ[c] += 1
            for c, p0, h, u, cf in r.tolist():
                if u >= 0 and c in chosen_cids and not bad_fa_p[u]:
                    vc_base.setdefault((c, h), Counter())[u] += 1
                    rc_base.setdefault(((c, h), u), set()).add(rec)
    for (c, h), v in filter_single_word_winners(tally_winners(vc_base, rc_base, 6, 2.8, 0.45, nh_p), names, nh_p, bad_fa_p).items():
        phs_c = names[c].split("|")[3].split()
        if (c, h) not in win_alt and h // 2 < len(phs_c) and phs_c[h // 2] not in COMPAT_PHONES:
            win_alt[(c, h)] = v

    must_re = re.compile(arg("--pattern", r"(\|lowest\||\|national\||^weather\|service\||\|severe\||\|issued\||\|interior\||\|sturdy\||\|building\||\|shelter\||\|basement\|)"))
    only_pat = "--only-pattern" in sys.argv
    want_keys = set()
    for c in chosen_cids:
        k = names[c]
        phs = k.split("|")[3].split()
        if len(phs) < min_ph or any(p not in id_of for p in phs):
            continue
        won_n = sum((c, h) in win_alt for h in range(2 * len(phs)))
        if won_n == 2 * len(phs):
            continue
        if (not only_pat and occ[c] >= min_occ) or (must_re.search(k) and occ[c] >= 12):
            want_keys.add(k)

    print(f"arch_pool: evaluating {len(want_keys)} recurring >= {min_ph}-phone contexts with incomplete count-vote winners...", flush=True)
    inst_map = instances(fe_dir, want_keys)
    pooled_out = {}
    t0 = time.time()

    for key in sorted(want_keys, key=lambda x: -occ[ctxs[x]]):
        cid = ctxs[key]
        phs = key.split("|")[3].split()
        m_s = 2 * len(phs)
        won_slots = {h: win_alt[(cid, h)][0] for h in range(m_s) if (cid, h) in win_alt}
        inst = inst_map.get(key, [])
        pools_arr = kept_sets = None
        obs_takes = []
        votes = [Counter() for _ in range(m_s)]
        for stem, i in inst[:48]:
            if len(obs_takes) >= 36:
                break
            if not (fa_dir / f"{stem}.wav").exists() or not (fa_dir / f"{stem}.TextGrid").exists():
                continue
            fw, _ = WD.fe_words(fe_dir / f"{stem}.fe")
            try:
                words, _ = W.tg_tiers(stem)
            except OSError:
                continue
            f2g = {a: b for ch in WD.chunks(fw, words) for a, b in ch}
            if i not in f2g:
                continue
            if pools_arr is None:
                prev_ph = fw[i - 1][1] if i > 0 else []
                next_ph = fw[i + 1][1] if i + 1 < len(fw) else []
                pools_arr, kept_sets = ctx_shortlist(phs, prev_ph, next_ph)
            a, b = words[f2g[i]][1] + shift, words[f2g[i]][2] + shift
            if b - a < 0.04 or b - a > 1.2 or a < 0.06:
                continue
            x, _ = sf.read(fa_dir / f"{stem}.wav", dtype="float32")
            obs = M.bandpass(x if x.ndim == 1 else x.mean(axis=1))
            if b * 8000 + 4000 > len(obs):
                continue
            labels, starts = WD.word_positions(phs, a, b, [])
            obs_w, starts_a = slice_obs(obs, np.asarray(starts, np.int64), b)
            labels_w = widen_compat(phs, labels, W.LABS)
            try:
                fsums = W.frame_sums(obs_w, starts_a, pools_arr, 1.0, W.WK)
                pruned = []
                for k_i, (pl, fs) in enumerate(zip(pools_arr, fsums)):
                    top_u = set(pl[np.argsort(-fs)[:40]].tolist())
                    if k_i in won_slots:
                        top_u.add(won_slots[k_i])
                    pruned.append(top_u)
                for k_i in range(m_s - 1, 0, -1):
                    pruned[k_i - 1] |= {u - 1 for u in pruned[k_i] if cont[u] and (u - 1) in kept_sets[k_i - 1]}
                for k_i in range(1, m_s):
                    pruned[k_i] |= {u + 1 for u in pruned[k_i - 1] if (u + 1) < n and cont[u + 1] and (u + 1) in kept_sets[k_i]}
                kept_take = [sorted(s_) for s_ in pruned]
                r = W.decode_obs(obs_w, labels_w, starts_a, [0] * m_s, kept=kept_take, sgn=1.0)
            except RuntimeError:
                continue
            if r is None:
                continue
            obs_takes.append((obs_w, labels_w, starts_a))
            for h, p in enumerate(r["positions"]):
                if float(p["conf"]) >= 0.45:
                    votes[h][int(p["unit"])] += 1

        # Require min_takes proportional to archive size (18 on huge archives, 12 on smaller speaker archives like Donna)
        min_takes = min(18, max(10, len(inst) // 2))
        if len(obs_takes) < min_takes:
            continue
        for h, u_w in won_slots.items():
            votes[h][u_w] += 20

        seg_votes = Counter()
        for h in range(m_s):
            for u, vc in votes[h].most_common(6):
                a_h, b_h = h, h
                while a_h > 0 and cont[u - (h - a_h)] and (u - (h - a_h) - 1) in kept_sets[a_h - 1]:
                    a_h -= 1
                while b_h + 1 < m_s and (u + (b_h + 1 - h)) < n and cont[u + (b_h + 1 - h)] and (u + (b_h + 1 - h)) in kept_sets[b_h + 1]:
                    b_h += 1
                u_a = u - (h - a_h)
                for s0 in range(a_h, b_h + 1):
                    for s1 in range(s0 + 1, b_h + 2):
                        seg_votes[(s0, s1, u_a + (s0 - a_h))] += vc
        by_start = {}
        for (s0, s1, u0), sc in seg_votes.items():
            by_start.setdefault(s0, []).append((sc + 8 * (s1 - s0), s1, u0))
        for s0 in by_start:
            by_start[s0].sort(reverse=True)
            by_start[s0] = by_start[s0][:8]

        beam = [(0, 0, [])]
        for pos in range(m_s):
            nxt = []
            for sc, nseg, seq in beam:
                if len(seq) != pos:
                    nxt.append((sc, nseg, seq))
                    continue
                if nseg >= 4:
                    continue
                for sg_sc, s1, u0 in by_start.get(pos, []):
                    if pos % 2 == 1 and pos > 0:
                        # Forbid cross-phone mid-phone cuts (same runtime rule as s215.c); on same-phone mid-phone cuts,
                        # require either JT-listed or an already count-voted anchor at pos
                        if (cls[seq[-1]] >> 1) != (cls[u0] >> 1):
                            continue
                        if pos not in won_slots:
                            ht, ct = vo.hash(np.array([seq[-1]]), np.array([u0]))
                            if not (ht[0] and 0.2 < ct[0] < 900):
                                continue
                    nxt.append((sc + sg_sc, nseg + 1, seq + list(range(u0, u0 + (s1 - pos)))))
            nxt.sort(reverse=True)
            beam = nxt[:40]

        cand_paths = [tuple(seq) for _, _, seq in beam if len(seq) == m_s][:20]
        if len(cand_paths) < 2:
            continue
        mat = np.zeros((len(obs_takes), len(cand_paths)), np.float64)
        valid_t = []
        for ti, (obs, lw, st_a) in enumerate(obs_takes):
            ok = True
            for pi, seq in enumerate(cand_paths):
                try:
                    ro = W.decode_obs(obs, lw, st_a, [0] * m_s, kept=[[u] for u in seq], sgn=1.0)
                except RuntimeError:
                    ok = False
                    break
                if ro is None:
                    ok = False
                    break
                mat[ti, pi] = float(ro["score"])
            if ok:
                valid_t.append(ti)
        if len(valid_t) < min_takes:
            continue
        mat = mat[valid_t]
        means = mat.mean(0)
        ord_p = np.argsort(-means)
        best_i = int(ord_p[0])
        best_seq = cand_paths[best_i]
        # Must agree with all existing count-voted slots of this context
        if any(best_seq[h] != u_w for h, u_w in won_slots.items()):
            continue

        prev_w = key.split("|")[0]
        added = {}
        for h in range(m_s):
            if h in won_slots:
                continue
            if h == 0 and prev_w != "^" and cont[best_seq[0]]:
                continue
            alts_i = [j for j in ord_p[1:] if cand_paths[j][h] != best_seq[h]]
            if not alts_i:
                # Unanimous across all beam paths: accept if directly voted or contiguous onset/continuation of a strongly voted unit
                v_own = votes[h][best_seq[h]]
                v_nxt = votes[h + 1][best_seq[h + 1]] if (h + 1 < m_s and best_seq[h + 1] == best_seq[h] + 1 and cont[best_seq[h + 1]]) else 0
                v_prv = votes[h - 1][best_seq[h - 1]] if (h > 0 and best_seq[h] == best_seq[h - 1] + 1 and cont[best_seq[h]]) else 0
                if v_own >= 5 or max(v_nxt, v_prv) >= 8:
                    added[str(h)] = [int(best_seq[h]), int(max(v_own, v_nxt, v_prv)), 0, len(valid_t)]
            else:
                d = mat[:, best_i] - mat[:, alts_i[0]]
                t_val = float(d.mean() / (d.std() / np.sqrt(len(d)) + 1e-9))
                if t_val >= t_min:
                    added[str(h)] = [int(best_seq[h]), int(round(t_val * 10)), 1, len(valid_t)]
        if added:
            pooled_out[key] = added
            print(f"  + {key:42s} ({len(valid_t)} takes): filled {len(added)}/{m_s - len(won_slots)} gap slots -> { {int(k): v[0] for k, v in sorted(added.items(), key=lambda x: int(x[0]))} }", flush=True)

    (out_vote / "pooled_winners.json").write_text(json.dumps(pooled_out, indent=2))
    print(f"arch_pool DONE in {time.time() - t0:.1f}s: {len(pooled_out)} contexts gained high-certainty pooled-path fills", flush=True)


if __name__ == "__main__":
    cmd = sys.argv[1]
    {"clean_shard": cmd_clean_shard, "clean_merge": cmd_clean_merge,
     "arch_plan": cmd_arch_plan, "arch_shard": cmd_arch_shard,
     "arch_pool": cmd_arch_pool, "arch_dense": cmd_arch_dense}[cmd]()
