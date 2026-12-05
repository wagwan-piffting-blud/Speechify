"""Bulk MTCUF Pooled Forced-Path Decoder for Uncovered Top-90% NWS Boilerplate & Common Locations.

Decodes ONLY genuine gaps in top-90% NWS vocabulary + top-300 locations across archive/<spk>_r2_{fe,fa},
strictly excluding held-out test stems and enforcing CrysMara keep_mask==1, using windowed WAV reads and
multi-worker parallel MTCUF forced-path pooling.
"""
import json
import multiprocessing as mp
import os
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import soundfile as sf

ROOT = Path("/home/wags/Documents/Speechify")
S2 = Path("/home/wags/ctmp/s2lab")
SCRATCH = Path("/home/wags/.gemini/antigravity-cli/brain/d2c12476-6fd1-4143-a00c-e57ecad577c3/scratch")

_WORKER_CTX = {}


def _init_worker(spk: str):
    if spk == "tom":
        vd = S2 / "restore_c2/voice/all"
        fa_dir = S2 / "archive/tom_r2_fa"
        fe_dir = S2 / "archive/tom_r2_fe"
        keep_mask = None
        min_valid_takes = 8
        t_thresh = 3.0
    else:
        vd = S2 / "donna/voice"
        fa_dir = S2 / "archive/donna_r2_fa"
        fe_dir = S2 / "archive/donna_r2_fe"
        b_cut = np.load(S2 / "s215model/donna_v8_add1_cut/golden/bundle.npz", allow_pickle=True)
        keep_mask = b_cut["keep"].copy()
        min_valid_takes = 5
        t_thresh = 2.7

    os.environ["S215_VD"] = str(vd)
    os.environ["MTCUF_DATA"] = str(vd / "mtcuf_data")
    os.environ["S215_ACOUSTIC"] = str(vd / "acoustic.npy")
    os.environ["MTCUF_WAYBACK"] = str(fa_dir)
    os.environ["MTCUF_MODE"] = "frame"

    sys.path.insert(0, str(ROOT / "reveng/s215"))
    sys.path.insert(0, str(ROOT / "reveng/spfy4/tools/voicebuild"))
    sys.path.insert(0, "/home/wags/Documents/mtcuf/tools")

    import vb_vin as V
    import wb_dense as WD
    import wb_tile as W
    from wb_tile import M
    from ccos_cmp import load as load_vin
    from ccos_file import runtime
    from compat_sounds import K_ALT_DEFAULT, build_compat
    from prsl_audit import own_keys
    from rank_fit import Voice
    from vote_alts_pass import bad_fa_mask, widen_compat

    W.WAYBACK = fa_dir
    W.MODE = "frame"
    W.FRAME_THREADS = 4
    M.lib()
    M.set_threads(4)

    vo = Voice(vd)
    n = vo.n
    vin_p = next(vd.glob("*.vin"))
    labels_v, raw = load_vin(vin_p)
    T = runtime(raw)
    nl = len(labels_v)
    id_of = {nm: i for i, nm in enumerate(labels_v) if nm}
    _, half = own_keys(vo)
    cls = vo.phone_center * 2 + np.where(half >= 0, half, 1)
    compat, short_alt = build_compat(labels_v, cls)
    n_cls = compat.shape[0]
    bad_fa = bad_fa_mask(vo, labels_v, cls)
    valid_audio = (W.ST[:n] >= 0) & (W.DU[:n] >= 40) & (W.DU[:n] <= 4000) & (~bad_fa)
    if keep_mask is not None:
        valid_audio &= (keep_mask[:n] != 0)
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

    _WORKER_CTX.update(
        WD=WD, W=W, M=M, vo=vo, n=n, cls=cls, cont=cont, widen_compat=widen_compat,
        ctx_shortlist=ctx_shortlist, fa_dir=fa_dir, fe_dir=fe_dir,
        min_valid_takes=min_valid_takes, t_thresh=t_thresh, tg_cache={},
    )


def _decode_one_candidate(item):
    _, _, key, inst = item
    WD = _WORKER_CTX["WD"]
    W = _WORKER_CTX["W"]
    M = _WORKER_CTX["M"]
    vo = _WORKER_CTX["vo"]
    n = _WORKER_CTX["n"]
    cls = _WORKER_CTX["cls"]
    cont = _WORKER_CTX["cont"]
    widen_compat = _WORKER_CTX["widen_compat"]
    ctx_shortlist = _WORKER_CTX["ctx_shortlist"]
    fa_dir = _WORKER_CTX["fa_dir"]
    fe_dir = _WORKER_CTX["fe_dir"]
    min_valid_takes = _WORKER_CTX["min_valid_takes"]
    t_thresh = _WORKER_CTX["t_thresh"]
    tg_cache = _WORKER_CTX["tg_cache"]

    w, ph_str, is_end = key.split("|")
    phs = ph_str.split()
    m_s = 2 * len(phs)
    obs_takes = []
    votes = [Counter() for _ in range(m_s)]
    modal_prev = Counter(x[2] for x in inst).most_common(1)[0][0]
    modal_next = Counter(x[3] for x in inst).most_common(1)[0][0]
    pools_arr, kept_sets = ctx_shortlist(phs, modal_prev, modal_next)
    shift = -0.036

    for stem, w_idx, _, _ in inst:
        if len(obs_takes) >= 16:
            break
        wav_p = fa_dir / f"{stem}.wav"
        tg_p = fa_dir / f"{stem}.TextGrid"
        if not wav_p.exists() or not tg_p.exists():
            continue
        if stem not in tg_cache:
            try:
                fw, _ = WD.fe_words(fe_dir / f"{stem}.fe")
                words, _ = W.tg_tiers(stem)
                f2g = {a: b for ch in WD.chunks(fw, words) for a, b in ch}
                inf = sf.info(wav_p)
                if len(tg_cache) > 2048:
                    tg_cache.clear()
                tg_cache[stem] = (words, f2g, inf.frames, inf.samplerate)
            except Exception:
                tg_cache[stem] = None
                continue
        if tg_cache[stem] is None:
            continue
        words, f2g, n_frames, sr = tg_cache[stem]
        if sr != 8000 or w_idx not in f2g:
            continue
        a, b = words[f2g[w_idx]][1] + shift, words[f2g[w_idx]][2] + shift
        if b - a < 0.05 or b - a > 1.25 or a < 0.06:
            continue
        win_lo = max(0, int(a * 8000) - 3600)
        win_hi = min(n_frames, int(b * 8000) + 2800)
        if win_hi - win_lo < 1200 or int(b * 8000) + 400 > n_frames:
            continue
        try:
            x, _ = sf.read(wav_p, start=win_lo, stop=win_hi, dtype="float32")
        except Exception:
            continue
        obs_win = M.bandpass(x if x.ndim == 1 else x.mean(axis=1))
        a_rel, b_rel = a - (win_lo / 8000.0), b - (win_lo / 8000.0)
        labels, starts = WD.word_positions(phs, a_rel, b_rel, [])
        starts_arr = np.asarray(starts, np.int64)
        s_lo = max(0, int(starts_arr[0]) - 2000)
        s_hi = min(len(obs_win), max(int(starts_arr[-1]) + 640, int(b_rel * 8000) + 720))
        obs_w = np.ascontiguousarray(obs_win[s_lo:s_hi])
        starts_a = starts_arr - s_lo
        labels_w = widen_compat(phs, labels, W.LABS)
        try:
            fsums = W.frame_sums(obs_w, starts_a, pools_arr, 1.0, W.WK)
            pruned = [set(pl[np.argsort(-fs)[:32]].tolist()) for pl, fs in zip(pools_arr, fsums)]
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
            if float(p["conf"]) >= 0.40:
                votes[h][int(p["unit"])] += 1

    if len(obs_takes) < min_valid_takes:
        return key, None

    seg_votes = Counter()
    for h in range(m_s):
        for u, vc in votes[h].most_common(5):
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
        by_start[s0] = by_start[s0][:6]

    beam = [(0, 0, [])]
    for pos in range(m_s):
        nxt = []
        for sc, nseg, seq in beam:
            if len(seq) != pos:
                nxt.append((sc, nseg, seq))
                continue
            if nseg >= 3:
                continue
            for sg_sc, s1, u0 in by_start.get(pos, []):
                if pos % 2 == 1 and pos > 0:
                    if (cls[seq[-1]] >> 1) != (cls[u0] >> 1):
                        continue
                    ht, ct = vo.hash(np.array([seq[-1]]), np.array([u0]))
                    if not (ht[0] and 0.2 < ct[0] < 900):
                        continue
                nxt.append((sc + sg_sc, nseg + 1, seq + list(range(u0, u0 + (s1 - pos)))))
        nxt.sort(reverse=True)
        beam = nxt[:24]

    cand_paths = [tuple(seq) for _, _, seq in beam if len(seq) == m_s][:6]
    if len(cand_paths) < 2:
        return key, None

    mat = np.zeros((len(obs_takes), len(cand_paths)), np.float64)
    valid_t = []
    for ti, (obs_w, lw, st_a) in enumerate(obs_takes):
        ok = True
        for pi, seq in enumerate(cand_paths):
            try:
                ro = W.decode_obs(obs_w, lw, st_a, [0] * m_s, kept=[[u] for u in seq], sgn=1.0)
            except RuntimeError:
                ok = False
                break
            if ro is None:
                ok = False
                break
            mat[ti, pi] = float(ro["score"])
        if ok:
            valid_t.append(ti)
    if len(valid_t) < min_valid_takes:
        return key, None
    mat = mat[valid_t]
    means = mat.mean(0)
    ord_p = np.argsort(-means)
    best_i = int(ord_p[0])
    best_seq = cand_paths[best_i]
    sec_i = int(ord_p[1])
    d_word = mat[:, best_i] - mat[:, sec_i]
    t_word = float(d_word.mean() / (d_word.std() / np.sqrt(len(d_word)) + 1e-9))

    slot_t = []
    for h in range(m_s):
        alts_i = [int(j) for j in ord_p[1:] if cand_paths[int(j)][h] != best_seq[h]]
        if not alts_i:
            v_own = votes[h][best_seq[h]]
            slot_t.append(round(max(float(v_own), t_word), 2))
        else:
            d_h = mat[:, best_i] - mat[:, alts_i[0]]
            th = float(d_h.mean() / (d_h.std() / np.sqrt(len(d_h)) + 1e-9))
            slot_t.append(round(th, 2))

    hi_trusted = m_s if (is_end == "$" or (m_s >= 4 and best_seq[-2] == best_seq[-3] + 1 and best_seq[-1] == best_seq[-2] + 1 and cont[best_seq[-2]] and cont[best_seq[-1]])) else (m_s - 2)
    trusted_slots = {
        str(h): [int(best_seq[h]), slot_t[h], int(votes[h][best_seq[h]])]
        for h in range(hi_trusted)
        if slot_t[h] >= t_thresh or votes[h][best_seq[h]] >= max(4, len(valid_t) // 3)
    }
    if len(trusted_slots) >= max(4, hi_trusted - 2):
        return key, {
            "seq": [int(u) for u in best_seq],
            "hi_trusted": hi_trusted,
            "takes": len(valid_t),
            "t_word": round(t_word, 2),
            "slot_t": slot_t,
            "trusted": trusted_slots,
        }
    return key, None


def run_pooled_decode_for_voice(spk: str):
    if spk == "tom":
        vd = S2 / "restore_c2/voice/all"
        clean_dense = S2 / "dense/tom_restored_c21_alts"
        clean_fe = S2 / "swife/tom"
        train_n = 1200
        vote_src = S2 / "vote/tom_r2"
        fe_dir = S2 / "archive/tom_r2_fe"
        out_dir = S2 / "vote/tom_pool_bulk"
        min_occ = 8
        max_cands = 260
    else:
        vd = S2 / "donna/voice"
        clean_dense = S2 / "dense/donna_cm_b2_alts"
        clean_fe = S2 / "swife/donna_b"
        train_n = 230
        vote_src = S2 / "vote/donna_r2"
        fe_dir = S2 / "archive/donna_r2_fe"
        out_dir = S2 / "vote/donna_pool_bulk"
        min_occ = 5
        max_cands = 260

    out_dir.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(ROOT / "reveng/s215"))
    sys.path.insert(0, str(ROOT / "reveng/spfy4/tools/voicebuild"))
    sys.path.insert(0, "/home/wags/Documents/mtcuf/tools")
    import wb_dense as WD
    from ccos_cmp import load as load_vin

    labels_v, _ = load_vin(next(vd.glob("*.vin")))
    id_of = {nm: i for i, nm in enumerate(labels_v) if nm}

    rng = np.random.default_rng(1)
    all_clean = sorted(p.stem for p in clean_dense.glob("*.json") if (clean_fe / f"{p.stem}.fe").exists())
    heldout_stems = set(rng.permutation(all_clean).tolist()[train_n:])
    ts_p = vote_src / "test_stems.json"
    if ts_p.exists():
        heldout_stems |= set(json.loads(ts_p.read_text()))

    gaps = json.loads((SCRATCH / "census_gaps.json").read_text())[spk]
    # Focus fresh MTCUF pooled decoding strictly on UNCOVERED top-90% words + UNCOVERED top-300 locations!
    want_words = set(gaps["miss_top90_decodable"]) | set(gaps["miss_locs_decodable"]) | set(gaps["top300_locs"][:180])

    print(f"[{spk}] Indexing {fe_dir} for {len(want_words)} uncovered boilerplate & location words...", flush=True)
    t_idx = time.time()
    by_key_rec = defaultdict(lambda: defaultdict(list))
    for fe_p in sorted(fe_dir.glob("*.fe")):
        stem = fe_p.stem
        if stem in heldout_stems:
            continue
        fw, _ = WD.fe_words(fe_p)
        nw = len(fw)
        rec_id = stem.rsplit("_", 1)[0]
        for i, (w, ph, brk_after, _) in enumerate(fw):
            if w not in want_words or len(ph) < 3 or len(ph) > 12:
                continue
            if any(p not in id_of for p in ph):
                continue
            is_end = "$" if (brk_after or i == nw - 1) else "M"
            k = f"{w}|{' '.join(ph)}|{is_end}"
            if len(by_key_rec[k][rec_id]) < 3:
                prev_ph = tuple(fw[i - 1][1][-2:]) if (i > 0 and not fw[i - 1][2]) else ()
                next_ph = tuple(fw[i + 1][1][:2]) if (not brk_after and i + 1 < nw) else ()
                by_key_rec[k][rec_id].append((stem, i, prev_ph, next_ph))

    candidates = []
    for k, recs in by_key_rec.items():
        lists = [recs[r] for r in sorted(recs)]
        spread = []
        depth = 0
        while len(spread) < 24 and any(depth < len(v) for v in lists):
            for v in lists:
                if depth < len(v):
                    spread.append(v[depth])
                    if len(spread) >= 24:
                        break
            depth += 1
        if len(spread) >= min_occ:
            candidates.append((len(spread), len(recs), k, spread))

    candidates.sort(key=lambda x: (-x[1], -x[0], x[2]))
    candidates = candidates[:max_cands]
    print(f"[{spk}] Indexed in {time.time() - t_idx:.1f}s -> running 4-worker parallel MTCUF decode on {len(candidates)} gap contexts...", flush=True)

    t0 = time.time()
    pooled_out = {}
    ctx_mp = mp.get_context("spawn")
    with ctx_mp.Pool(processes=4, initializer=_init_worker, initargs=(spk,)) as pool:
        for idx_c, (key, res) in enumerate(pool.imap_unordered(_decode_one_candidate, candidates, chunksize=4)):
            if res is not None:
                pooled_out[key] = res
            if (idx_c + 1) % 40 == 0 or idx_c + 1 == len(candidates):
                print(f"  [{spk}] {idx_c + 1}/{len(candidates)} ({time.time() - t0:.1f}s) -> {len(pooled_out)} high-certainty pooled words", flush=True)

    out_p = out_dir / "pooled_words.json"
    out_p.write_text(json.dumps(pooled_out, indent=2))
    print(f"[{spk}] DONE in {time.time() - t0:.1f}s: saved {len(pooled_out)} pooled words to {out_p}", flush=True)


if __name__ == "__main__":
    cmd = sys.argv[1]
    which = sys.argv[2] if len(sys.argv) > 2 else "both"
    if cmd == "decode":
        if which in ("tom", "both"):
            run_pooled_decode_for_voice("tom")
        if which in ("donna", "both"):
            run_pooled_decode_for_voice("donna")
