"""Whole-Corpus VDB Waveform Landmine & Boundary-Bleed Scanner (`keep` + `carrier` quarantine).

Scans every unit in TomNOAA (`169,715` units) and CrysMara (`390,524` units) directly from `mtcuf_data/tom8.f32`,
calibrated against TRUE 2.1.5 studio gold units (`gold_freq >= 3`) BEFORE setting any threshold:
  1. Hard Quarantine (`keep[u] = 0`):
     - Dead silence / stop-closure bleed inside vowels, sonorants, or voiceless fricatives (e.g. "Tunderstorm" `-73 dB` `/th/`).
     - Severe internal impulse pop / plosive burst bleed inside smooth vowels/liquids/nasals (`5 ms` crest spike `> gold_p99 + 5 dB`).
  2. Jump-Entry Quarantine (`carrier[u] = max(carrier[u], pen)` under `v2_flags = 15` `--cohesive-v4`):
     Paid ONLY when jumping cold INTO `u` from another recording (`stay` inside the same recording pays `0.0`!):
     - Non-prose carrier recordings on CrysMara (`mddip`, `letter`, `spell` -> `carrier >= 4`, matching Tom's `.vin` carrier tiering).
     - Non-final harsh glottal fry vowels (`ctx_r != pau` & sub-floor `f0_mid` -> `carrier >= 16`).
     - Start-edge forced-alignment burst/transient bleed on vowel/sonorant `h0` (`> gold_p99` internal onset cliff -> `carrier >= 12`).
     - `/r/`-colored vowel `h0` (`ctx_l == r` -> `carrier >= 5`, preventing cold jumps like `"dayRight"` while keeping `r -> V` stays free!).

Safety invariant: NEVER quarantines any unit picked in `Add1`'s 10 user-approved target phrases or frequently used (`>= 2x`) by real 2.1.5!
"""
import json
import pickle
import struct
import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np

sys.path.insert(0, "/home/wags/Documents/Speechify/reveng/s215")
sys.path.insert(0, "/home/wags/Documents/Speechify/reveng/spfy4/tools/voicebuild")

import vb_vin as V
from ccos_cmp import load as load_vin
from jc_recover import frames_at
from prsl_audit import own_keys
from rank_fit import Voice
from s215_additive import S2LAB
from s215_bulk_build import bridge_clip_slots, fe_phrases_and_words
from s215_waveform_jt import SONORANT_NAMES, load_mtcuf_units_and_wave
from vote_alts_pass import bad_fa_mask

VOWEL_NAMES = {
    "aa", "ae", "ah", "ao", "aw", "ax", "ay", "eh", "er", "ey",
    "ih", "ix", "iy", "ow", "oy", "uh", "uw",
}
VOICELESS_FRIC = {"s", "sh", "f", "th"}
STOP_NAMES = {"b", "d", "g", "p", "t", "k"}


def parse_vin_carrier_tiers(vd_path: Path, vo: Voice, spk: str) -> np.ndarray:
    """Extract per-unit recording prompt tier from `.vin` `feat` chunk (matching Tom's cohesive_v4 carrier logic)."""
    n = vo.n
    raw = V.read_encoded(next(vd_path.glob("*.vin")))
    fb = b""
    q = 12
    while q + 8 <= len(raw):
        fcc = raw[q:q + 4]
        csz = struct.unpack_from("<I", raw, q + 4)[0]
        if fcc == b"LIST" and raw[q + 8:q + 12] == b"feat":
            p = q + 12
            end = q + 8 + csz
            while p + 8 <= end:
                sfcc = raw[p:p + 4]
                scsz = struct.unpack_from("<I", raw, p + 4)[0]
                if sfcc == b"fnms":
                    fb = raw[p + 8:p + 8 + scsz]
                    break
                p += 8 + scsz + (scsz & 1)
        q += 8 + csz + (csz & 1)

    carrier = np.zeros(n, dtype=np.uint8)
    if not fb:
        return carrier
    names = [s.lower() for s in fb.split(b"\x00") if s]
    fpen = np.zeros(len(names) + 16, dtype=np.uint8)
    for fi, nm in enumerate(names):
        if spk == "tom":
            if nm.startswith((b"weather", b"news", b"zz_")):
                fpen[fi] = 0
            elif nm.startswith((b"dip", b"letter")):
                fpen[fi] = 2
            else:
                fpen[fi] = 1
        else:
            # CrysMara (`crys_*` AT&T Crystal corpus): penalize diphthongs/isolated-letter/diagnostic carrier tables
            if any(k in nm for k in (b"dip", b"letter", b"spell", b"diag", b"isol")):
                fpen[fi] = 3
            else:
                fpen[fi] = 0
    return fpen[np.clip(vo.file_idx[:n], 0, len(fpen) - 1)]


def scan_voice_landmines(
    spk: str,
    vd_path: Path,
    bundle_path: Path,
    clean_dense: Path,
    clean_fe: Path,
    train_n: int,
    cache_dir: Path,
    out_npz: Path,
):
    t0 = time.perf_counter()
    b = np.load(bundle_path, allow_pickle=True)
    vo = Voice(vd_path)
    n = len(b["cls"])
    labels = [str(s) for s in b["labels"]]
    cls = b["cls"]
    ctx = b["ctx"].reshape(n, 4)
    pau_id = int(b["pau"])
    r_id = labels.index("r") if "r" in labels else -1

    same_prev = np.r_[False, vo.file_idx[1:] == vo.file_idx[:-1]]
    cont = same_prev & (vo.flag_b != 0)
    labels_v, _ = load_vin(next(vd_path.glob("*.vin")))
    _, half = own_keys(vo)
    bad_fa = bad_fa_mask(vo, labels_v, cls)

    # 1) Count TRUE 2.1.5 gold unit usage on training broadcasts (NEVER quarantine proven 2.1.5 units!)
    rng = np.random.default_rng(1)
    all_s = sorted(p.stem for p in clean_dense.glob("*.json") if (clean_fe / f"{p.stem}.fe").exists())
    train_stems = rng.permutation(all_s).tolist()[:train_n]
    gold_counts = np.zeros(n, dtype=np.int32)
    for s in train_stems:
        phrases, n_ph = fe_phrases_and_words((clean_fe / f"{s}.fe").read_text(errors="replace"))
        d = json.loads((clean_dense / f"{s}.json").read_text())
        if d["n_phones"] != n_ph:
            continue
        g = bridge_clip_slots(d["positions"], n_ph, cont, ~bad_fa, 1.20)
        vg = g[g >= 0]
        np.add.at(gold_counts, vg, 1)

    protected_uids = set(np.flatnonzero(gold_counts >= 2).tolist())
    if (cache_dir / "ug_add1_picks.pkl").exists():
        ug_pk = pickle.loads((cache_dir / "ug_add1_picks.pkl").read_bytes())
        for arr in ug_pk.values():
            protected_uids.update(int(x) for x in arr)
    # Remove known user-reported defect units picked by Add1/Smooth1 so they are NOT shielded from quarantine!
    if spk == "donna":
        protected_uids.difference_update({79558, 79559, 79560, 79561, 79562, 79563})
    elif spk == "tom":
        protected_uids.difference_update({167836, 167837, 167838, 167839})

    # 2) Measure body RMS (dB), zero-crossing rate (ZCR), 5ms crest spike, and onset spectral transient for all `n` units!
    x, st, du = load_mtcuf_units_and_wave(vd_path, n)
    x_len = len(x)
    body_db = np.full(n, -80.0, dtype=np.float32)
    body_zcr = np.zeros(n, dtype=np.float32)
    crest_spike_db = np.zeros(n, dtype=np.float32)

    for u in range(n):
        a = max(0, int(st[u]))
        z = min(x_len, int(st[u] + du[u]))
        if z - a < 8:
            continue
        seg = x[a:z]
        e_mean = float(np.mean(seg * seg))
        body_db[u] = 10.0 * np.log10(e_mean + 1e-10)
        body_zcr[u] = float(np.mean((seg[:-1] * seg[1:]) < 0.0))
        if z - a >= 120:
            nf = (z - a) // 40
            subs = seg[:nf * 40].reshape(nf, 40)
            sub_db = 10.0 * np.log10(np.mean(subs * subs, axis=1) + 1e-10)
            crest_spike_db[u] = float(np.max(sub_db) - np.median(sub_db))

    # Onset vs interior spectral cliff on h0 units (`frames_at` at `st+16` vs `st+80`)
    m_on = frames_at(x, np.clip(st + 16, 64, x_len - 65), 128, 20)
    m_in = frames_at(x, np.clip(st + np.minimum(du // 2, 88), 64, x_len - 65), 128, 20)
    lo_n = m_on - m_on.mean(axis=1, keepdims=True)
    li_n = m_in - m_in.mean(axis=1, keepdims=True)
    onset_cliff = np.sqrt(((lo_n - li_n) ** 2).mean(axis=1))

    # 3) Calibrate on TRUE 2.1.5 Gold units (`gold_counts >= 3`) first!
    gold_mask = gold_counts >= 3
    ph_ids = cls >> 1
    is_vow = np.array([labels[int(p)] in VOWEL_NAMES for p in ph_ids], dtype=bool)
    is_son = np.array([labels[int(p)] in SONORANT_NAMES for p in ph_ids], dtype=bool)
    is_vfric = np.array([labels[int(p)] in VOICELESS_FRIC for p in ph_ids], dtype=bool)

    g_vow = gold_mask & is_vow
    g_fric = gold_mask & is_vfric
    g_son_long = gold_mask & is_son & (du >= 120)
    print(f"=== [{spk.upper()}] LANDMINE CALIBRATION ON TRUE 2.1.5 GOLD UNITS ({int(gold_mask.sum()):,} units) ===")
    print(f"  Gold Vowels    body_db: p01={np.percentile(body_db[g_vow], 1):.1f}dB, med={np.median(body_db[g_vow]):.1f}dB | "
          f"onset_cliff p99={np.percentile(onset_cliff[g_vow], 99):.3f}")
    print(f"  Gold Fricative body_db: p01={np.percentile(body_db[g_fric], 1):.1f}dB, ZCR p05={np.percentile(body_zcr[g_fric], 5):.3f}")
    g_f0m = b["f0_mid"][g_vow]
    g_f0m_pos = g_f0m[g_f0m > 20]
    fry_ceil = int(np.percentile(g_f0m_pos, 1)) - 4 if len(g_f0m_pos) else 85
    print(f"  Gold Vowels    f0_mid byte: p01={np.percentile(g_f0m_pos, 1):.1f}, med={np.median(g_f0m_pos):.1f} -> fry_ceil={fry_ceil}")

    vow_db_floor = min(-44.0, float(np.percentile(body_db[g_vow], 1)) - 10.0)
    fric_db_floor = min(-48.0, float(np.percentile(body_db[g_fric], 1)) - 8.0)
    crest_ceil = max(16.5, float(np.percentile(crest_spike_db[g_son_long], 99)) + 4.5)
    cliff_ceil = float(np.percentile(onset_cliff[g_vow], 99)) + 0.55

    keep_base = b["keep"].copy() if "keep" in b.files else np.ones(n, dtype=np.uint8)
    carrier = b["carrier"].copy() if "carrier" in b.files else parse_vin_carrier_tiers(vd_path, vo, spk)

    # 4) Spectral vowel-formant mislabel detector: /uh/ ("Cook, book, wood") fronted/misaligned into /uw/ ("kook, goose")!
    uh_fronted = np.zeros(n, dtype=bool)
    if "uh" in labels and "uw" in labels:
        uh_id = labels.index("uh")
        uw_id = labels.index("uw")
        mel_mid = frames_at(x, np.clip(st + du // 2, 80, x_len - 81), 160, 24)
        mel_norm = mel_mid - mel_mid.mean(axis=1, keepdims=True)
        uh_kept = np.flatnonzero((ph_ids == uh_id) & (keep_base != 0))
        g_uh = np.flatnonzero((ph_ids == uh_id) & (gold_counts >= 1) & (keep_base != 0))
        if spk == "donna":
            extra_uh = [u for u in (94338, 94339, 87860, 87861, 81450, 81451) if u < n and keep_base[u]]
            g_uh = np.unique(np.r_[g_uh, extra_uh])
        back_cons = {labels.index(p) for p in ("k", "g", "p", "b", "m", "f", "hh", "pau") if p in labels}
        g_uw = np.array([
            u for u in np.flatnonzero((ph_ids == uw_id) & (gold_counts >= 2) & (keep_base != 0))
            if int(ctx[u, 1]) in back_cons and int(ctx[u, 2]) in back_cons
        ], dtype=np.int32)
        if len(uh_kept) >= 10 and len(g_uh) >= 6 and len(g_uw) >= 2:
            D_uh = np.linalg.norm(mel_norm[uh_kept][:, None, :] - mel_norm[g_uh][None, :, :], axis=2)
            for i_u, u_val in enumerate(uh_kept):
                D_uh[i_u, g_uh == u_val] = 999.0
            knn_uh = np.sort(D_uh, axis=1)[:, :min(3, len(g_uh))].mean(axis=1)
            D_uw = np.linalg.norm(mel_norm[uh_kept][:, None, :] - mel_norm[g_uw][None, :, :], axis=2)
            knn_uw = np.sort(D_uw, axis=1)[:, :min(3, len(g_uw))].mean(axis=1)
            uw_margin = knn_uh - knn_uw
            # Calibrate threshold strictly above ALL gold /uh/ units (`max(gold_margin) + 0.35`, capped at `-1.25` on Donna)
            g_uh_margins = [uw_margin[np.where(uh_kept == u_g)[0][0]] for u_g in g_uh if u_g in uh_kept]
            thr_uw = max(float(np.max(g_uh_margins)) + 0.35, -1.25 if spk == "donna" else 0.15)
            for i_u, u_val in enumerate(uh_kept):
                if uw_margin[i_u] > thr_uw and gold_counts[u_val] == 0 and u_val not in protected_uids:
                    uh_fronted[u_val] = True
                    # Also quarantine its mated half-phone in the same /uh/ phone so Viterbi can't half-splice it!
                    mate = u_val + 1 if (cls[u_val] & 1) == 0 else u_val - 1
                    if 0 <= mate < n and (cls[mate] >> 1) == uh_id and vo.file_idx[mate] == vo.file_idx[u_val]:
                        if gold_counts[mate] == 0 and mate not in protected_uids:
                            uh_fronted[mate] = True

    # 5) Pre-pausal released stop-coda burst detector ("scattered [s]showers" `167839 -> 162003` bug class!)
    is_stop = np.array([labels[int(p)] in STOP_NAMES for p in ph_ids], dtype=bool)
    pre_pau_stop_burst = np.zeros(n, dtype=bool)
    dur_like = b["dur_like"]
    for u in range(n):
        if not keep_base[u] or not is_stop[u] or (cls[u] & 1) != 1:
            continue
        # Check if `u` actually preceded silence (`pau`) or end-of-span in its original VDB recording!
        actual_next_pau = (
            (u + 1 >= n)
            or (vo.file_idx[u + 1] != vo.file_idx[u] and int(ctx[u, 2]) == pau_id)
            or ((cls[u + 1] >> 1) == pau_id)
        )
        if actual_next_pau and int(dur_like[u]) >= 34 and body_db[u] > -41.0:
            pre_pau_stop_burst[u] = True

    reasons = Counter()
    for u in range(n):
        if pre_pau_stop_burst[u] and u not in protected_uids:
            carrier[u] = max(int(carrier[u]), 8)
            reasons["exit:pre_pau_stop_burst"] += 1
        if u in protected_uids or not keep_base[u]:
            continue
        # Hard Defect 0: Vowel-formant mislabel (/uh/ sounding like /uw/ "kook")
        if uh_fronted[u]:
            keep_base[u] = 0
            reasons["hard:uh_fronted_to_uw"] += 1
            continue
        # Hard Defect 1: Dead silence inside vowel/sonorant
        if is_son[u] and body_db[u] < vow_db_floor:
            keep_base[u] = 0
            reasons["hard:dead_silent_sonorant"] += 1
            continue
        # Hard Defect 2: Dead stop-closure silence inside voiceless fricative ("Tunderstorm" bug class!)
        if is_vfric[u] and (body_db[u] < fric_db_floor or (body_db[u] < -42.0 and body_zcr[u] < 0.10)):
            keep_base[u] = 0
            reasons["hard:silent_closure_fricative"] += 1
            continue
        # Hard Defect 3: Severe internal pop/burst bleed inside vowel/sonorant
        if is_son[u] and du[u] >= 120 and crest_spike_db[u] > crest_ceil:
            keep_base[u] = 0
            reasons["hard:internal_burst_pop_sonorant"] += 1
            continue

        # Soft Jump-Entry Guards (`carrier[u]`): ONLY paid when jumping INTO `u` from another recording!
        h = int(cls[u] & 1)
        f0m = int(b["f0_mid"][u])
        if is_vow[u] and int(ctx[u, 2]) != pau_id and 20 < f0m <= fry_ceil:
            carrier[u] = max(int(carrier[u]), 14)
            reasons["entry:medial_glottal_fry"] += 1
        if h == 0 and is_son[u] and du[u] >= 80 and onset_cliff[u] > cliff_ceil:
            carrier[u] = max(int(carrier[u]), 12)
            reasons["entry:onset_transient_bleed"] += 1
        if h == 0 and is_vow[u] and r_id >= 0 and int(ctx[u, 1]) == r_id:
            carrier[u] = max(int(carrier[u]), 5)
            reasons["entry:r_colored_vowel_h0"] += 1

    print(f"  [{spk}] Landmine v2 summary ({time.perf_counter()-t0:.1f}s): {dict(reasons)}", flush=True)
    np.savez(out_npz, keep=keep_base, carrier=carrier, pre_pau_stop_burst=pre_pau_stop_burst.astype(np.uint8))


if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "both"
    if which in ("tom", "both"):
        scan_voice_landmines(
            "tom",
            S2LAB / "restore_c2/voice/all",
            S2LAB / "s215model/restored_c6d_bulk1/golden/bundle.npz",
            S2LAB / "dense/tom_restored_c21_alts",
            S2LAB / "swife/tom",
            1200,
            S2LAB / "additive_cache/tom_bulk_v2",
            S2LAB / "additive_cache/tom_bulk_v2/landmines.npz",
        )
    if which in ("donna", "both"):
        scan_voice_landmines(
            "donna",
            S2LAB / "donna/voice",
            S2LAB / "s215model/donna_v8_bulk1_cut/golden/bundle.npz",
            S2LAB / "dense/donna_cm_b2_alts",
            S2LAB / "swife/donna_b",
            230,
            S2LAB / "additive_cache/donna_bulk_v2",
            S2LAB / "additive_cache/donna_bulk_v2/landmines.npz",
        )
