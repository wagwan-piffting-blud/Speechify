"""Compute Physical Waveform Splice Continuity Costs (`jt_cost`) on GPU from VDB Audio (`mtcuf_data`).

Measures three direct physical properties of every listed (and un-pruned 2.1.5) unit pair `(lu -> ru)` right across
the exact WSOLA 10 ms (`80` samples @ 8 kHz) overlap-add splice boundary:
  1. 1-2-1 Multi-Frame Log-Mel Formant & Spectral-Slope Distance (`60..3900 Hz`, 24 mel bands at `-8ms, -3ms` vs `+3ms, +8ms`)
  2. Boundary Log-RMS Energy Step (in dB) across voiced sonorants/vowels
  3. True WSOLA Optimal-Lag Normalized Cross-Correlation (`max_{k in 0..80, step 2} NCC(tail_80[lu], head_160[ru][k:k+80])`),
     which directly measures pitch-period phase alignment & absence of phase-cancellation warble inside WSOLA's linear crossfade.

Calibrated first against TRUE contiguous studio transitions (`ru == lu + 1, cont[ru] == 1`) vs real 2.1.5 non-contiguous
splices vs random same-phone splices (per Obsidian's calibration rule).
"""
import os
import sys
import time
from pathlib import Path

import numpy as np
import torch

sys.path.insert(0, "/home/wags/Documents/mtcuf")
sys.path.insert(0, "/home/wags/Documents/Speechify/reveng/s215")

from jc_recover import frames_at
from rank_fit import Voice

S2LAB = Path("/home/wags/ctmp/s2lab")

SONORANT_NAMES = {
    "aa", "ae", "ah", "ao", "aw", "ax", "ay", "eh", "el", "en", "er", "ey",
    "ih", "ix", "iy", "l", "m", "n", "ng", "ow", "oy", "r", "uh", "uw", "w", "y", "dx",
}


def load_mtcuf_units_and_wave(vd_path: Path, n_units: int):
    os.environ["MTCUF_DATA"] = str(vd_path / "mtcuf_data")
    import importlib
    import mtcuf.paths as mp
    import mtcuf.voicedb as mv
    importlib.reload(mp)
    importlib.reload(mv)
    st, du, _, _ = mv.units()
    st = st[:n_units].astype(np.int64)
    du = du[:n_units].astype(np.int64)
    x = np.memmap(mp.TOM8, np.float32, "r")
    return x, st, du


def extract_unit_boundary_tensors(x: np.ndarray, st: np.ndarray, du: np.ndarray, n: int):
    """Extract boundary log-mel frames, dB RMS, and WSOLA 80/160-sample waveform windows for all `n` units."""
    end_pos = st + du
    # 20 ms (160-sample @ 8kHz) Hamming log-mel frames centred 3 ms (24 samp) and 8 ms (64 samp) inside each edge
    m_e0 = frames_at(x, np.clip(end_pos - 24, 80, len(x) - 81), 160, 24)
    m_e1 = frames_at(x, np.clip(end_pos - 64, 80, len(x) - 81), 160, 24)
    m_s0 = frames_at(x, np.clip(st + 24, 80, len(x) - 81), 160, 24)
    m_s1 = frames_at(x, np.clip(st + 64, 80, len(x) - 81), 160, 24)

    # Extract 80-sample tail [end-80 : end] and 160-sample head [st : st+160] for exact WSOLA lag search!
    W = 80
    CORR_HEAD = 160
    tail80 = np.zeros((n, W), dtype=np.float32)
    head160 = np.zeros((n, CORR_HEAD), dtype=np.float32)
    rms_e = np.zeros(n, dtype=np.float32)
    rms_s = np.zeros(n, dtype=np.float32)

    t_off = np.arange(-W, 0, dtype=np.int64)
    h_off = np.arange(0, CORR_HEAD, dtype=np.int64)
    x_len = len(x)
    for a in range(0, n, 16384):
        b = min(n, a + 16384)
        t_idx = np.clip(end_pos[a:b, None] + t_off[None, :], 0, x_len - 1)
        h_idx = np.clip(st[a:b, None] + h_off[None, :], 0, x_len - 1)
        tb = x[t_idx]
        hb = x[h_idx]
        tail80[a:b] = tb
        head160[a:b] = hb
        rms_e[a:b] = 10.0 * np.log10(np.mean(tb ** 2, axis=1) + 1e-10)
        rms_s[a:b] = 10.0 * np.log10(np.mean(hb[:, :W] ** 2, axis=1) + 1e-10)

    return m_e0, m_e1, m_s0, m_s1, rms_e, rms_s, tail80, head160


def score_pairs_gpu(
    lu: np.ndarray,
    ru: np.ndarray,
    cont: np.ndarray,
    f0_mid: np.ndarray,
    f0_end: np.ndarray,
    f0_start: np.ndarray,
    is_son: np.ndarray,
    m_e0: np.ndarray,
    m_e1: np.ndarray,
    m_s0: np.ndarray,
    m_s1: np.ndarray,
    rms_e: np.ndarray,
    rms_s: np.ndarray,
    tail80: np.ndarray,
    head160: np.ndarray,
    device: str = "cuda",
):
    """Return `(mel_dist, db_jump, max_ncc, f0_jump, both_voiced, both_son)` for arbitrary `(lu, ru)` pairs on CUDA."""
    dev = torch.device(device)
    n = len(cont)
    me0 = torch.tensor(m_e0, device=dev)
    me1 = torch.tensor(m_e1, device=dev)
    ms0 = torch.tensor(m_s0, device=dev)
    ms1 = torch.tensor(m_s1, device=dev)
    re_t = torch.tensor(rms_e, device=dev)
    rs_t = torch.tensor(rms_s, device=dev)
    t80 = torch.tensor(tail80, device=dev)
    h160 = torch.tensor(head160, device=dev)
    cont_t = torch.tensor(cont.astype(np.bool_), device=dev)
    v_end = torch.tensor((f0_mid > 20) | (f0_end > 20), device=dev)
    v_st = torch.tensor((f0_start > 20) | (f0_mid > 20), device=dev)
    f0l = torch.tensor(np.where(f0_end > 20, f0_end, f0_mid).astype(np.float32), device=dev)
    f0r = torch.tensor(np.where(f0_start > 20, f0_start, f0_mid).astype(np.float32), device=dev)
    son_t = torch.tensor(is_son.astype(np.bool_), device=dev)

    M = len(lu)
    out_mel = np.empty(M, dtype=np.float32)
    out_db = np.empty(M, dtype=np.float32)
    out_ncc = np.empty(M, dtype=np.float32)
    out_df0 = np.empty(M, dtype=np.float32)
    out_vv = np.empty(M, dtype=np.bool_)
    out_ss = np.empty(M, dtype=np.bool_)

    B = 32768
    with torch.no_grad():
        for a in range(0, M, B):
            b = min(M, a + B)
            l_i = torch.tensor(lu[a:b], dtype=torch.long, device=dev)
            r_i = torch.tensor(ru[a:b], dtype=torch.long, device=dev)
            r_prev = torch.clamp(r_i - 1, 0, n - 1)
            l_next = torch.clamp(l_i + 1, 0, n - 1)

            # 1) 1-2-1 Log-Mel Spectral + Trajectory Slope Distance (mean-removed per frame for spectral shape + separate dB)
            le0 = me0[l_i] - me0[l_i].mean(dim=1, keepdim=True)
            rs0 = ms0[r_i] - ms0[r_i].mean(dim=1, keepdim=True)
            re0_p = me0[r_prev] - me0[r_prev].mean(dim=1, keepdim=True)
            ls0_n = ms0[l_next] - ms0[l_next].mean(dim=1, keepdim=True)

            d_es = torch.sqrt(((le0 - rs0) ** 2).mean(dim=1) + 1e-8)
            d_ee = torch.where(cont_t[r_i], torch.sqrt(((le0 - re0_p) ** 2).mean(dim=1) + 1e-8), d_es)
            d_ss = torch.where(cont_t[l_next], torch.sqrt(((ls0_n - rs0) ** 2).mean(dim=1) + 1e-8), d_es)
            # Also spectral velocity continuity across the seam: (me0[l] - me1[l]) vs (ms1[r] - ms0[r])
            vel_l = me0[l_i] - me1[l_i]
            vel_r = ms1[r_i] - ms0[r_i]
            d_vel = torch.sqrt(((vel_l - vel_r) ** 2).mean(dim=1) + 1e-8)
            mel_121 = 0.50 * d_es + 0.20 * d_ee + 0.20 * d_ss + 0.10 * d_vel

            # 2) Boundary RMS step in dB
            db_step = torch.abs(re_t[l_i] - rs_t[r_i])

            # 3) Exact WSOLA 41-lag (0..80 step 2) Normalized Cross-Correlation!
            tl = t80[l_i]  # [B, 80]
            tl_norm = torch.sqrt((tl * tl).sum(dim=1, keepdim=True) + 1e-8)
            tl_u = tl / tl_norm  # [B, 80]
            hd = h160[r_i]  # [B, 160]
            # Unfold 80-sample windows at step 2 -> [B, 41, 80]
            wins = hd.unfold(dimension=1, size=80, step=2)
            w_norm = torch.sqrt((wins * wins).sum(dim=2) + 1e-8)
            dots = torch.einsum("bw,blw->bl", tl_u, wins) / w_norm
            best_ncc = dots.max(dim=1).values

            vv = v_end[l_i] & v_st[r_i]
            ss = son_t[l_i] & son_t[r_i]
            df0 = torch.where(vv, torch.abs(f0l[l_i] - f0r[r_i]), torch.zeros_like(db_step))

            out_mel[a:b] = mel_121.cpu().numpy()
            out_db[a:b] = db_step.cpu().numpy()
            out_ncc[a:b] = best_ncc.cpu().numpy()
            out_df0[a:b] = df0.cpu().numpy()
            out_vv[a:b] = vv.cpu().numpy()
            out_ss[a:b] = ss.cpu().numpy()

    return out_mel, out_db, out_ncc, out_df0, out_vv, out_ss


def calibrate_and_reprice_voice(spk: str, vd_path: Path, bundle_path: Path, out_npz: Path):
    t0 = time.perf_counter()
    b = np.load(bundle_path, allow_pickle=True)
    vo = Voice(vd_path)
    n = len(b["cls"])
    labels = [str(s) for s in b["labels"]]
    son_ids = {i for i, nm in enumerate(labels) if nm in SONORANT_NAMES}
    cls = b["cls"]
    is_son = np.array([(int(c) >> 1) in son_ids for c in cls], dtype=np.bool_)
    cont = b["cont"].astype(np.bool_)

    x, st, du = load_mtcuf_units_and_wave(vd_path, n)
    m_e0, m_e1, m_s0, m_s1, rms_e, rms_s, tail80, head160 = extract_unit_boundary_tensors(x, st, du, n)
    print(f"[{spk}] Extracted waveform boundary tensors for {n:,} units in {time.perf_counter()-t0:.1f}s", flush=True)

    # Calibration Control 1: TRUE contiguous studio continuations (`u-1 -> u` where `cont[u]==1`)
    rng = np.random.default_rng(42)
    nat_r = np.flatnonzero(cont)
    nat_r = nat_r[(nat_r > 1) & (nat_r < n - 1)]
    nat_r = rng.choice(nat_r, size=min(40000, len(nat_r)), replace=False)
    nat_l = nat_r - 1
    c_mel, c_db, c_ncc, c_df0, c_vv, c_ss = score_pairs_gpu(
        nat_l, nat_r, cont, b["f0_mid"], b["f0_end"], b["f0_start"], is_son,
        m_e0, m_e1, m_s0, m_s1, rms_e, rms_s, tail80, head160,
    )

    # Calibration Control 2: Random non-contiguous pairs of the SAME phoneme transition
    order = np.lexsort((rng.random(n), cls))
    perm_map = np.empty(n, np.int64)
    perm_map[order] = np.roll(order, 1)
    rnd_r = perm_map[nat_r]
    fair = (cls[rnd_r] == cls[nat_r]) & (rnd_r != nat_r)
    r_mel, r_db, r_ncc, r_df0, r_vv, r_ss = score_pairs_gpu(
        nat_l[fair], rnd_r[fair], cont, b["f0_mid"], b["f0_end"], b["f0_start"], is_son,
        m_e0, m_e1, m_s0, m_s1, rms_e, rms_s, tail80, head160,
    )

    # Calibration Control 3: All listed `jt_left -> ru` pairs in `bundle.npz`!
    ptr = b["jt_ptr"]
    jt_left = b["jt_left"]
    jt_cost = b["jt_cost"].copy()
    jt_ru = np.repeat(np.arange(n, dtype=np.int32), np.diff(ptr))
    l_mel, l_db, l_ncc, l_df0, l_vv, l_ss = score_pairs_gpu(
        jt_left, jt_ru, cont, b["f0_mid"], b["f0_end"], b["f0_start"], is_son,
        m_e0, m_e1, m_s0, m_s1, rms_e, rms_s, tail80, head160,
    )

    print(f"=== [{spk.upper()}] WAVEFORM SPLICE CALIBRATION (True Contiguous vs Listed jt_left vs Random Same-Class) ===")
    for tag, mm, dd, nn, vv in [
        ("TRUE Studio Contiguous", c_mel, c_db, c_ncc, c_vv),
        ("Listed .vin jt_left   ", l_mel, l_db, l_ncc, l_vv),
        ("Random Same-Class Cut ", r_mel, r_db, r_ncc, r_vv),
    ]:
        print(f"  {tag}: mel_121 med={np.median(mm):.3f} (p90={np.percentile(mm,90):.3f}) | "
              f"dB_step med={np.median(dd):.2f}dB (p90={np.percentile(dd,90):.2f}dB) | "
              f"voiced WSOLA NCC med={np.median(nn[vv]):.3f} (p10={np.percentile(nn[vv],10):.3f})")

    corr_old = float(np.corrcoef(l_mel, jt_cost)[0, 1])
    print(f"  Correlation of direct waveform mel_121 with existing jt_cost: r = {corr_old:.3f}", flush=True)

    # Compute physically grounded discontinuity surcharge on listed pairs:
    #   - Clean joins (matching TRUE studio p75) get ~0 surcharge so native smoothness & scale stay intact!
    #   - Joins with formant/spectral-shape jump > studio p75, voiced RMS jump > 4.0 dB, or poor WSOLA voiced
    #     phase alignment (max_ncc < 0.72) pay proportional smooth penalties!
    mel_thr = float(np.percentile(c_mel, 75))
    mel_sd = float(np.std(c_mel) + 1e-6)
    z_mel_excess = np.maximum(0.0, (l_mel - mel_thr) / mel_sd)
    db_excess = np.where(l_ss, np.maximum(0.0, l_db - 4.0) / 4.0, np.maximum(0.0, l_db - 7.5) / 5.0)
    ncc_clash = np.where(l_vv, np.maximum(0.0, 0.72 - l_ncc) / 0.25, 0.0)

    if spk == "donna":
        # On CrysMara, old jt_cost was transferred from male Tom's jc_net! Blend 55% existing + 45% direct female
        # waveform cost + voiced phase/RMS/sonorant discontinuity surcharges!
        wav_base = 0.35 + 0.58 * (l_mel / float(np.median(l_mel))) + 0.04 * l_df0
        repriced = 0.55 * jt_cost + 0.45 * wav_base + 0.28 * z_mel_excess + 0.30 * db_excess + 0.38 * ncc_clash
    else:
        # On TomNOAA, keep SpeechWorks' real .vin jt_cost and add physical waveform formant/RMS/WSOLA-phase guards!
        repriced = jt_cost + 0.22 * z_mel_excess + 0.25 * db_excess + 0.32 * ncc_clash

    repriced = repriced.astype(np.float32)
    out_npz.parent.mkdir(parents=True, exist_ok=True)
    np.savez(
        out_npz,
        jt_cost_wav=repriced,
        l_mel=l_mel,
        l_db=l_db,
        l_ncc=l_ncc,
        m_e0=m_e0,
        m_s0=m_s0,
        rms_e=rms_e,
        rms_s=rms_s,
    )
    print(f"  Saved {out_npz} (repriced med={np.median(repriced):.3f}, p90={np.percentile(repriced,90):.3f}) in {time.perf_counter()-t0:.1f}s\n", flush=True)


if __name__ == "__main__":
    calibrate_and_reprice_voice(
        "tom",
        S2LAB / "restore_c2/voice/all",
        S2LAB / "s215model/restored_c6d_bulk1/golden/bundle.npz",
        S2LAB / "additive_cache/tom_bulk_v2/wav_jt_reprice.npz",
    )
    calibrate_and_reprice_voice(
        "donna",
        S2LAB / "donna/voice",
        S2LAB / "s215model/donna_v8_bulk1_cut/golden/bundle.npz",
        S2LAB / "additive_cache/donna_bulk_v2/wav_jt_reprice.npz",
    )
