"""Sparse Zero-Regression Additive Bounding-Box GBDT Uplift for Speechify 2.1.5 (.s215) models.

Appends compact, two-sided bounding-box residual trees onto frozen Git HEAD LightGBM models
(stay.txt, unit.txt, entry.txt, pair.txt) while keeping all base trees and global voice tables
(bundle.npz: llr, carrier, T, U, uprops, prop_sd, curve, weights, v2_flags) frozen.

Why two-sided bounding-box trees instead of greedy one-sided splits:
  Standard GBDT nodes test one-sided half-spaces (x_f <= thr vs x_f > thr), which extend to +/-inf
  and can fire on unseen prose sentences outside the training anchor distribution (~2% slot churn).
  A two-sided bounding-box tree in SGBT v2 tests `lo_f < x_f <= hi_f` on:
    1. Exact phoneme+half class (`f[43]`),
    2. Unit acoustic/prosodic signature (`U[u]` in `f[14..42]`), and
    3. Template-invariant pentaphone & prosodic word/phrase structure (`ctx_cost`, `cat`, `brk`),
  routing all out-of-box inputs to exact IEEE-754 `+0.0` leaves (`0`-ULP change to base scores) and
  verified to have `0` hits across millions of external anchor rows.

Usage:
  /home/wags/.venvs/speechify/bin/python reveng/s215/s215_additive.py [tom|donna|both]
"""
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

import lightgbm as lgb
import numpy as np

ROOT = Path("/home/wags/Documents/Speechify")
S2LAB = Path("/home/wags/ctmp/s2lab")
SYNTH = Path("/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth")
CHECK = Path("/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_s215_check")
DUMPER = Path("/home/wags/.gemini/antigravity-cli/brain/d2c12476-6fd1-4143-a00c-e57ecad577c3/scratch/s215_dump_feats")
PY = Path("/home/wags/.venvs/speechify/bin/python")

# Unit-intrinsic columns of F (from m->U[u, 0..28] copied into f[14..42])
UNIT_COLS = (14, 15, 16, 17, 18, 28, 29, 30, 31, 32)
# Context columns of F that stay invariant across sentence templates when word-internal / role-fixed:
#   0..3: pentaphone ctx_cost(ll, l, r, rr)
#   4..7: exact neighbour match flags
#   45..48: cat stress, syl_pos, word_pos, POS
#   52: edge
#   75..78: brk phones/words to phrase start/end (note: col 69 next-phrase-open is added only for comma-final rules!)
INVARIANT_CAND_COLS = (0, 1, 2, 3, 4, 5, 6, 7, 45, 46, 48, 52, 75, 76, 77, 78)


def clean_z(arr: np.ndarray) -> np.ndarray:
    out = arr.astype(np.float64, copy=True)
    out[np.abs(out) < 1e-35] = 0.0
    return out


def extract_fe_and_tg(voice_dir: Path, model_path: Path, text: str, fe_out: Path, tg_out: Path):
    """Run spfy_synth once on `text` (with .s2r active) to capture exact tagged FE and stock tg."""
    if fe_out.exists() and tg_out.exists():
        return
    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        tf = td_p / "t.txt"
        tf.write_text(text, encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
        env.update({
            "SPFY_2_MODE": "1",
            "SPFY_S215_MODEL": str(model_path),
            "SPFY_FE_RAW_DUMP": "1",
            "SPFY_HP_COMP_DUMP": "1",
        })
        r = subprocess.run(
            [str(SYNTH), "-s", "--16k", "--no-update-check", "-f", str(tf), str(voice_dir), str(td_p / "o.wav")],
            capture_output=True, text=True, errors="replace", env=env, cwd=str(ROOT), check=True,
        )
        lines = r.stderr.splitlines()
        fe_idxs = [i for i, ln in enumerate(lines) if ln.startswith("[fe-raw]")]
        assert len(fe_idxs) >= 2, f"Expected 2 [fe-raw] passes on: {text}"
        fe_str = lines[fe_idxs[0]][8:].strip()
        phrases, cur_p, last_hp = [], [], None
        for ln in lines[fe_idxs[0]:fe_idxs[1]]:
            if ln.startswith('{"hp_comp_slot"'):
                h = json.loads(ln)
                if last_hp is not None and h["hp"] <= last_hp:
                    phrases.append(cur_p)
                    cur_p = []
                last_hp = h["hp"]
                cur_p.append([np.nan] * 5)
            elif ln.startswith('{"hp_comp"') and cur_p and np.isnan(cur_p[-1][0]):
                c = json.loads(ln)
                cur_p[-1] = [c["dm"], c["dv"], c["fm"], c["fv"], c["vact"]]
        if cur_p:
            phrases.append(cur_p)
        non_pau = []
        for p in phrases:
            non_pau.extend(p[2:-2])
        tg = np.array(non_pau, dtype=np.float32)
        fe_out.parent.mkdir(parents=True, exist_ok=True)
        tg_out.parent.mkdir(parents=True, exist_ok=True)
        fe_out.write_text(fe_str, encoding="utf-8")
        np.save(tg_out, tg)


def parse_fe_words(fe_str: str):
    """Return [(word_lower, [phones], slot_start), ...] matching s215 non-pause slot indexing."""
    out = []
    s = 0
    for tok in re.findall(r"<[^>]*>", fe_str):
        ph = re.findall(r"([a-z]+)\(p", tok)
        if not ph:
            continue
        w = tok[1:].split()[0].lower()
        out.append((w, ph, s))
        s += 2 * len(ph)
    return out


def load_dumped_feats(model_path: Path, fe_path: Path, tg_path: Path):
    """Call C s215_dump_feats to obtain exact runtime F (nc x NF) and look (nc x 12) per slot."""
    with tempfile.TemporaryDirectory() as td:
        bf = Path(td) / "f.bin"
        subprocess.run([str(DUMPER), "feats", str(model_path), str(fe_path), str(tg_path), str(bf)], check=True)
        raw = bf.read_bytes()
    n_slots, nf, nprop = struct.unpack_from("<III", raw, 0)
    off = 12 + n_slots * 33 * 4 + n_slots * nprop * 4
    picks = np.frombuffer(raw, dtype="<i4", count=n_slots, offset=off).copy()
    off += n_slots * 4
    slots = []
    for _ in range(n_slots):
        nc = struct.unpack_from("<I", raw, off)[0]
        off += 4
        if nc == 0:
            slots.append(None)
            continue
        cand = np.frombuffer(raw, dtype="<i4", count=nc, offset=off).copy()
        off += nc * 4
        F = np.frombuffer(raw, dtype="<f4", count=nc * nf, offset=off).reshape(nc, nf).copy()
        off += nc * nf * 4
        look = np.frombuffer(raw, dtype="<f4", count=nc * 12, offset=off).reshape(nc, 12).copy()
        off += nc * 12 * 4
        off += nc * (8 + 4 + 4)
        slots.append((cand, F, look))
    return picks, slots


def make_box_tree_block(bounds: list, val: float) -> str:
    """Create a LightGBM Tree block (without Tree=N header line) firing `val` iff lo < x_f <= hi for all (f, lo, hi)."""
    m = len(bounds)
    n_int = 2 * m
    n_leaves = 2 * m + 1
    sf, th, dt, lc, rc = [], [], [], [], []
    for k, (f, lo, hi) in enumerate(bounds):
        sf.append(int(f))
        th.append(float(lo))
        dt.append(2)
        lc.append(-(2 * k + 2))
        rc.append(2 * k + 1)

        sf.append(int(f))
        th.append(float(hi))
        dt.append(2)
        lc.append(-1 if k == m - 1 else (2 * k + 2))
        rc.append(-(2 * k + 3))
    lv = [float(val)] + [0.0] * (2 * m)
    lines = [
        "0",
        f"num_leaves={n_leaves}",
        "num_cat=0",
        "split_feature=" + " ".join(str(x) for x in sf),
        "split_gain=" + " ".join("1" for _ in range(n_int)),
        "threshold=" + " ".join(repr(x) for x in th),
        "decision_type=" + " ".join(str(x) for x in dt),
        "left_child=" + " ".join(str(x) for x in lc),
        "right_child=" + " ".join(str(x) for x in rc),
        "leaf_value=" + " ".join(repr(x) for x in lv),
        "leaf_weight=" + " ".join("1" for _ in range(n_leaves)),
        "leaf_count=" + " ".join("1" for _ in range(n_leaves)),
        "internal_value=" + " ".join("0" for _ in range(n_int)),
        "internal_weight=" + " ".join("1" for _ in range(n_int)),
        "internal_count=" + " ".join("1" for _ in range(n_int)),
        "is_linear=0",
        "shrinkage=1",
        "",
    ]
    return "\n".join(lines)


def build_verified_boxes(F_anc: np.ndarray, rule_rows: dict):
    """Build one tight, template-generalizing bounding box per (rule_key, unit) verified to have 0 hits in F_anc.

    rule_rows: {(rule_key, u_id): (list_of_F_vectors, want_stay_cont)}
    Returns: (stay_blocks, unit_blocks, entry_blocks)
    """
    F_anc_z = F_anc
    stay_blocks, unit_blocks, entry_blocks = [], [], []
    leaked = 0

    for (rkey, uid), (vecs, want_stay) in sorted(rule_rows.items()):
        X = clean_z(np.vstack(vecs))  # (K_templates, NF)
        c_val = float(X[0, 43])
        assert np.all(np.abs(X[:, 43] - c_val) < 1e-3), f"Mixed classes in {rkey}"

        bounds = [(43, c_val - 0.25, c_val + 0.25)]
        # 1. Unit-specific acoustic/prosodic signature (100% sentence-invariant!)
        for uf in UNIT_COLS:
            vmin, vmax = float(X[:, uf].min()), float(X[:, uf].max())
            bounds.append((uf, vmin - 1e-4, vmax + 1e-4))

        # 2. Template-invariant pentaphone & local prosodic features (spread <= 1e-3 across all diverse templates!)
        cand_cols = INVARIANT_CAND_COLS + ((69,) if rkey.startswith(("inc:", "for:")) else ())
        for cf in cand_cols:
            vmin, vmax = float(X[:, cf].min()), float(X[:, cf].max())
            if vmax - vmin <= 1e-3:
                tol = 1e-3 if cf < 4 else 0.15
                bounds.append((cf, vmin - tol, vmax + tol))

        # Check external anchor hits (fast progressive filter starting from exact class + unit signature!)
        mask = (F_anc_z[:, 43] > c_val - 0.25) & (F_anc_z[:, 43] <= c_val + 0.25)
        idx = np.flatnonzero(mask)
        for bf, blo, bhi in bounds[1:]:
            if len(idx) == 0:
                break
            sub = F_anc_z[idx, bf]
            idx = idx[(sub > blo) & (sub <= bhi)]

        # If any external anchor row still matched (e.g. same unit inside a foil phrase like 'leave a brief message'),
        # add the tightest separating context column from F with generous margin around X!
        if len(idx) > 0:
            used_f = {b[0] for b in bounds}
            best_add = None
            for cf in range(F_anc_z.shape[1]):
                if cf in used_f:
                    continue
                vmin, vmax = float(X[:, cf].min()), float(X[:, cf].max())
                pad = max(0.25 * (vmax - vmin), 0.05)
                blo, bhi = vmin - pad, vmax + pad
                rem = int(np.sum((F_anc_z[idx, cf] > blo) & (F_anc_z[idx, cf] <= bhi)))
                if best_add is None or (rem, vmax - vmin) < (best_add[0], best_add[1]):
                    best_add = (rem, vmax - vmin, cf, blo, bhi)
                if rem == 0 and (vmax - vmin) < 2.0:
                    break
            if best_add is not None:
                _, _, cf, blo, bhi = best_add
                bounds.append((cf, blo, bhi))
                sub = F_anc_z[idx, cf]
                idx = idx[(sub > blo) & (sub <= bhi)]

        if len(idx) > 0:
            leaked += len(idx)
            print(f"    WARNING: {rkey} u={uid} still has {len(idx)} anchor hits -> skipping!", flush=True)
            continue

        # Verify 100% of positive template instances pass the box!
        ok_pos = np.ones(len(X), dtype=bool)
        for bf, blo, bhi in bounds:
            ok_pos &= (X[:, bf] > blo) & (X[:, bf] <= bhi)
        assert np.all(ok_pos), f"Box failed own positive rows on {rkey}"

        unit_blocks.append(make_box_tree_block(bounds, +45.0))
        entry_blocks.append(make_box_tree_block(bounds, +25.0))
        if want_stay:
            stay_blocks.append(make_box_tree_block(bounds, -10.0))

    print(f"    Built {len(unit_blocks)} unit/entry/pair boxes and {len(stay_blocks)} stay boxes (anchor leaks: {leaked})", flush=True)
    return stay_blocks, unit_blocks, entry_blocks


def append_trees_to_model_txt(src_txt_path: Path, dst_txt_path: Path, tree_blocks_list: list):
    base_txt = src_txt_path.read_text()
    if not tree_blocks_list:
        dst_txt_path.write_text(base_txt)
        return
    base_m = lgb.Booster(model_file=str(src_txt_path))
    n_base = base_m.num_trees()
    head_b, _, rest_b = base_txt.partition("\nTree=")
    head_lines = [ln for ln in head_b.split("\n") if not ln.startswith("tree_sizes=")]
    body_b, sep_b, tail_b = ("\nTree=" + rest_b).partition("end of trees")

    spliced = []
    for ti, blk in enumerate(tree_blocks_list):
        lines = blk.split("\n")
        lines[0] = f"{n_base + ti}"
        spliced.append("\nTree=" + "\n".join(lines))

    merged = "\n".join(head_lines) + body_b + "".join(spliced) + "\n" + sep_b + tail_b
    dst_txt_path.write_text(merged)
    mm = lgb.Booster(model_file=str(dst_txt_path))
    assert mm.num_trees() == n_base + len(tree_blocks_list)


FOIL_SENTENCES = [
    "A light breeze blew across the harbor all night long.",
    "Turn right at the traffic light before the railroad crossing.",
    "The morning flight from Boston arrived right on time.",
    "Bright sunlight reflected off the calm mountain lake.",
    "Choose a quiet location away from heavy street noise.",
    "The weather station recorded a new daily rainfall record.",
    "Every child received a warm coat before winter arrived.",
    "Several counties, including Dane and Rock, reported light snow.",
    "Breakfast is included with every hotel reservation.",
    "Fresh food and clean water were distributed at the shelter.",
    "Please sign at the bottom of page four and return the form.",
    "Forty four passengers boarded the express bus downtown.",
    "International flights depart from Terminal Four every afternoon.",
    "A strong coastal storm brought high waves to the peninsula.",
    "Cold weather will persist across the northern plains tonight.",
    "Leave a brief message with your name and telephone number.",
    "Please leave a message after the tone.",
    "An iceberg drifted slowly past the research vessel.",
    "The train from Hamburg arrived at platform three.",
    "Thunder rumbled in the distance just before sunset.",
    "National parks attract millions of visitors every summer.",
    "The international airport will open a new concourse in May.",
]


def gather_anchors_and_rules(
    voice_dir: Path,
    base_model: Path,
    cache_dir: Path,
    precomp_dirs: list,
    forbidden_substrings: tuple,
    max_precomp: int,
    uplift_specs: list,
):
    cache_dir.mkdir(parents=True, exist_ok=True)
    F_anc_list = []

    anchor_pairs = []
    for fe_d, tg_d in precomp_dirs:
        if len(anchor_pairs) >= max_precomp:
            break
        cands_fe = sorted(Path(fe_d).glob("*.fe"))
        step = max(1, len(cands_fe) // max(1, max_precomp))
        for fe_p in cands_fe[::step]:
            if len(anchor_pairs) >= max_precomp:
                break
            tg_p = Path(tg_d) / f"{fe_p.stem}.npy"
            if not tg_p.exists():
                continue
            fe_txt = fe_p.read_text(errors="replace").lower()
            if any(sub in fe_txt for sub in forbidden_substrings):
                continue
            anchor_pairs.append((fe_p.stem, fe_p, tg_p))

    for idx, txt in enumerate(FOIL_SENTENCES):
        fe_p = cache_dir / f"foil_v2_{idx:02d}.fe"
        tg_p = cache_dir / f"foil_v2_{idx:02d}.npy"
        extract_fe_and_tg(voice_dir, base_model, txt, fe_p, tg_p)
        anchor_pairs.append((f"foil_v2_{idx:02d}", fe_p, tg_p))

    anc_tsv = cache_dir / "anchors_v2.tsv"
    anc_bin = cache_dir / "anchors_v2.bin"
    anc_tsv.write_text("\n".join(f"{pid}\t{fe}\t{tg}" for pid, fe, tg in anchor_pairs) + "\n")
    subprocess.run([str(DUMPER), "anchors", str(base_model), str(anc_tsv), "90", str(anc_bin)], check=True)
    raw_anc = anc_bin.read_bytes()
    tot_rows, nf_a, ne_a = struct.unpack_from("<III", raw_anc, 0)
    E_batch = np.frombuffer(raw_anc, dtype="<f4", count=tot_rows * ne_a, offset=12).reshape(tot_rows, ne_a)
    F_anc_list.append(E_batch[:, :nf_a].copy())
    del E_batch, raw_anc
    anc_bin.unlink(missing_ok=True)

    rule_rows = {}  # (rkey, uid) -> ([F_row, ...], want_stay)
    for idx, (txt, resolver_fn) in enumerate(uplift_specs):
        fe_p = cache_dir / f"up_v2_{idx:03d}.fe"
        tg_p = cache_dir / f"up_v2_{idx:03d}.npy"
        extract_fe_and_tg(voice_dir, base_model, txt, fe_p, tg_p)
        words = parse_fe_words(fe_p.read_text(encoding="utf-8"))
        picks, slots = load_dumped_feats(base_model, fe_p, tg_p)
        slot_rules = resolver_fn(words, picks)
        for s_idx, sl in enumerate(slots):
            if sl is None:
                continue
            cand, F, _ = sl
            if s_idx not in slot_rules:
                F_anc_list.append(F)
                continue
            rkey, good_uids, want_stay = slot_rules[s_idx]
            for ci, u in enumerate(cand):
                u_i = int(u)
                if u_i in good_uids:
                    key = (rkey, u_i)
                    if key not in rule_rows:
                        rule_rows[key] = ([], want_stay)
                    rule_rows[key][0].append(F[ci:ci + 1])

    F_anc = clean_z(np.vstack(F_anc_list))
    print(f"  Anchor verification matrix: {len(F_anc):,} rows; distinct (slot_role, unit) targets: {len(rule_rows)}", flush=True)
    return F_anc, rule_rows


def build_tom(tag: str = "restored_c6d_add1"):
    print(f"=== Building TomNOAA Additive Model: {tag} ===", flush=True)
    base_dir = S2LAB / "s215model/restored_c6d"
    base_chain = S2LAB / "s215model/restored_c6/chain"
    base_props = S2LAB / "s215model/restored_c6/props"
    base_model = base_dir / "tomnoaa.s215"
    out_dir = S2LAB / "s215model" / tag
    if out_dir.exists():
        shutil.rmtree(out_dir)
    (out_dir / "chain").mkdir(parents=True)
    (out_dir / "props").mkdir(parents=True)
    (out_dir / "golden").mkdir(parents=True)

    for p in base_props.iterdir():
        if p.is_file():
            shutil.copy2(p, out_dir / "props" / p.name)
    for p in base_chain.iterdir():
        if p.is_file() and p.suffix == ".txt":
            shutil.copy2(p, out_dir / "chain" / p.name)

    loc_seq = [160107, 160108, 93330, 93331, 93332, 93333, 115462, 115463, 115464, 115465,
               161321, 161322, 161323, 161324, 161325, 161326]
    inc_seq = [48354, 48355, 48356, 48357, 48358, 48359, 135119, 135120, 135121, 135122, 70664, 70665]
    chi_seq = list(range(103719, 103733))
    day_tail = [84201, 84202, 84203, 84204, 84205, 84206]

    def res_loc_inc(words, picks):
        rules = {}
        for wi, (w, ph, s0) in enumerate(words):
            if wi == 0 and w == "locations" and len(ph) == 8:
                for k in range(16):
                    rules[s0 + k] = (f"loc:{k:02d}", {loc_seq[k]}, k > 0 and loc_seq[k] == loc_seq[k - 1] + 1)
            elif w == "include" and len(ph) == 6:
                for k in range(12):
                    rules[s0 + k] = (f"inc:{k:02d}", {inc_seq[k]}, k > 0 and inc_seq[k] == inc_seq[k - 1] + 1)
        return rules

    def res_children(words, picks):
        rules = {}
        for w, ph, s0 in words:
            if w == "children" and len(ph) == 7:
                for k in range(14):
                    rules[s0 + k] = (f"chi:{k:02d}", {chi_seq[k]}, k > 0)
        return rules

    def res_daylight(words, picks):
        rules = {}
        for w, ph, s0 in words:
            if w == "daylight" and len(ph) == 5:
                for k in range(6):
                    rules[s0 + 4 + k] = (f"day:{k:02d}", {day_tail[k]}, k > 0)
        return rules

    tom_specs = [
        ("Locations impacted include, Sioux Falls, Brandon, Tea, and Harrisburg.", res_loc_inc),
        ("Locations impacted include Chicago, Aurora, Joliet, and Naperville.", res_loc_inc),
        ("Locations impacted include Dallas, Fort Worth, Arlington, and Plano.", res_loc_inc),
        ("Locations impacted include Milwaukee, Waukesha, West Allis, and Brookfield.", res_loc_inc),
        ("Locations in the warning include Pittsburgh, Monroeville, and Bethel Park.", res_loc_inc),
        ("Locations in the path include Rapid City, Box Elder, and Piedmont.", res_loc_inc),
        ("This includes children, the elderly, and people with special needs.", res_children),
        ("Young children and outdoor pets should never be left unattended in vehicles.", res_children),
        ("Schools and day care centers will dismiss children early ahead of the storm.", res_children),
        ("Keep children away from fast moving floodwaters, culverts, and storm drains.", res_children),
        ("Children should remain indoors during severe weather.", res_children),
        ("Parents should make sure children wear warm layers.", res_children),
        ("Until 815 PM Eastern Daylight Time.", res_daylight),
        ("At 432 PM Eastern Daylight Time, severe thunderstorms were located along a line.", res_daylight),
        ("Until 930 PM Central Daylight Time.", res_daylight),
        ("At 615 PM Mountain Daylight Time, Doppler radar indicated a severe storm.", res_daylight),
        ("Until 745 PM Pacific Daylight Time, a flash flood warning remains in effect.", res_daylight),
        ("Visibility was reduced to one mile even in broad daylight.", res_daylight),
    ]

    F_anc, rule_rows = gather_anchors_and_rules(
        voice_dir=ROOT / "en-US/tomnoaa",
        base_model=base_model,
        cache_dir=S2LAB / "additive_cache/tom_c6d",
        precomp_dirs=[
            (S2LAB / "swife/tom", S2LAB / "tgt/tom"),
            (S2LAB / "archive/restored_c3_fe", S2LAB / "archive/restored_c3_tgt"),
        ],
        forbidden_substrings=("<locations ", "<include ", "<children ", "<daylight "),
        max_precomp=32,
        uplift_specs=tom_specs,
    )

    blk_stay, blk_unit, blk_entry = build_verified_boxes(F_anc, rule_rows)
    append_trees_to_model_txt(base_chain / "stay.txt", out_dir / "chain/stay.txt", blk_stay)
    append_trees_to_model_txt(base_chain / "unit.txt", out_dir / "chain/unit.txt", blk_unit)
    append_trees_to_model_txt(base_chain / "entry.txt", out_dir / "chain/entry.txt", blk_entry)
    append_trees_to_model_txt(base_chain / "pair.txt", out_dir / "chain/pair.txt", blk_entry)

    print("  Exporting 3 golden parity clips and verifying 0-ULP C parity...", flush=True)
    w_json = str(np.load(base_dir / "golden/bundle.npz", allow_pickle=True)["weights"])
    cmd = (
        f"source tom_env.sh && "
        f"export S215_FE={S2LAB}/swife/tom S215_TG={S2LAB}/tgt/tom S215_CLIPS=/mnt/d/__crs/wayback_by_speaker/tom "
        f"S215_SPLIT=1200,1230,1335 MTCUF_DATA={S2LAB}/restore_c2/voice/all/mtcuf_data "
        f"S215_VD={S2LAB}/restore_c2/voice/all S215_DENSE={S2LAB}/dense/tom_restored_c21_alts "
        f"S215_ACOUSTIC={S2LAB}/restore_c2/voice/all/acoustic.npy && "
        f"{PY} tom_chain.py --train 1200 --dev 30 --test 25 --eval-at 1200 --k 300 --lists --targets $S215_TG "
        f"--negs all --max-negs 56 --entry lambdarank --join-net {S2LAB}/s215model/restored_c6/jc_net.npz "
        f"--jt --contour-v3 --cohesive-v4 --f0-gain 1.32 --curve --unit --pair --m-unlisted 20 --p-unlisted 24 "
        f"--target-term --fast --pair-keep 8 --procs 22 --weak-joins 0.0 --breaks --no-diag --no-stock "
        f"--props {out_dir}/props --extra {S2LAB}/archive/restored_c3_fe,{S2LAB}/archive/restored_c3_dense,{S2LAB}/archive/restored_c3_tgt,1.0 "
        f"--extra-skip stay --per-clip 120 --extra-unit-cap 16 "
        f"--load {out_dir}/chain --golden {out_dir}/golden --golden-clips 3 --golden-weights '{w_json}'"
    )
    subprocess.run(["bash", "-lc", cmd], cwd=str(ROOT / "reveng/s215"), check=True, stdout=open(out_dir / "5_golden.log", "w"), stderr=subprocess.STDOUT)
    shutil.copy2(base_dir / "golden/bundle.npz", out_dir / "golden/bundle.npz")
    subprocess.run([str(PY), "s215_pack.py", "model", str(out_dir / "golden"), str(out_dir / "chain"), str(out_dir / "props"), str(out_dir / "tomnoaa.s215")],
                   cwd=str(ROOT / "reveng/s215"), check=True)
    subprocess.run([str(PY), "s215_pack.py", "gold", str(out_dir / "golden")], cwd=str(ROOT / "reveng/s215"), check=True)
    golds = sorted((out_dir / "golden").glob("*.gold"))
    chk = subprocess.run([str(CHECK), str(out_dir / "tomnoaa.s215"), "--fe", str(S2LAB / "swife/tom"), *[str(g) for g in golds]],
                         capture_output=True, text=True, check=True)
    (out_dir / "8_check.txt").write_text(chk.stdout)
    print("\n".join(chk.stdout.splitlines()[-8:]), flush=True)


def build_donna(tag: str = "donna_v8_add1"):
    print(f"=== Building CrysMara Additive Model: {tag} (+ {tag}_cut) ===", flush=True)
    base_uncut = S2LAB / "s215model/donna_v8"
    base_cut = S2LAB / "s215model/donna_v8_cut"
    out_dir = S2LAB / "s215model" / tag
    out_cut = S2LAB / "s215model" / f"{tag}_cut"
    for d in (out_dir, out_cut):
        if d.exists():
            shutil.rmtree(d)
    (out_dir / "chain").mkdir(parents=True)
    (out_dir / "props").mkdir(parents=True)
    (out_dir / "golden").mkdir(parents=True)
    (out_cut / "golden").mkdir(parents=True)

    for p in (base_uncut / "props").iterdir():
        if p.is_file():
            shutil.copy2(p, out_dir / "props" / p.name)
    for p in (base_uncut / "chain").iterdir():
        if p.is_file() and p.suffix == ".txt":
            shutil.copy2(p, out_dir / "chain" / p.name)

    b_cut = np.load(base_cut / "golden/bundle.npz", allow_pickle=True)
    d_cut = {k: b_cut[k] for k in b_cut.files}
    keep_mask = d_cut["keep"].copy()
    corrupt_units = (
        list(range(91886, 91892))
        + list(range(141346, 141352))
        + [252270, 252271]
        + [61926, 61927, 61944, 61945, 61946, 61947]
    )
    for u in corrupt_units:
        keep_mask[u] = 0
    d_cut["keep"] = keep_mask

    b_uncut = np.load(base_uncut / "golden/bundle.npz", allow_pickle=True)
    old_ptr, old_left, old_cost = b_uncut["jt_ptr"], b_uncut["jt_left"], b_uncut["jt_cost"]
    n_units = len(keep_mask)
    new_ptr = np.zeros(n_units + 1, dtype=old_ptr.dtype)
    kept_l, kept_c, cur = [], [], 0
    for r in range(n_units):
        a, b = int(old_ptr[r]), int(old_ptr[r + 1])
        if keep_mask[r] and b > a:
            ls = old_left[a:b]
            sel = keep_mask[ls] != 0
            if np.any(sel):
                kept_l.append(ls[sel])
                kept_c.append(old_cost[a:b][sel])
                cur += int(np.sum(sel))
        new_ptr[r + 1] = cur
    d_cut["jt_ptr"] = new_ptr
    d_cut["jt_left"] = np.concatenate(kept_l)
    d_cut["jt_cost"] = np.concatenate(kept_c)
    np.savez(out_cut / "golden/bundle.npz", **d_cut)

    tmp_base_s215 = out_cut / "base_masked.s215"
    subprocess.run([str(PY), "s215_pack.py", "model", str(out_cut / "golden"), str(base_uncut / "chain"), str(base_uncut / "props"), str(tmp_base_s215)],
                   cwd=str(ROOT / "reveng/s215"), check=True)

    for_seq = [179664, 179665, 179666, 179667, 179668, 179669]
    the_seq = [270312, 270313, 270314, 270315]
    nat_seq = [238280, 238281, 238282, 238283, 238284, 238285, 227428, 227429, 227430, 227431, 213120, 213121]
    urg_seq = list(range(305732, 305740)) + [171690, 171691]
    wea_seq = [230984, 230985, 230986, 230987, 230988, 230989, 230990, 230991]
    msg_seq = list(range(343800, 343810))
    thun_18 = [285604, 285605, 285606, 285607, 213922, 213923, 213924, 213925] + list(range(101452, 101462))
    burg_6 = [113416, 113417, 113418, 113419, 174394, 174395]
    lou_14 = list(range(231304, 231312)) + burg_6

    def res_donna(words, picks):
        rules = {}
        for wi, (w, ph, s0) in enumerate(words):
            if w == "for" and ph == ["f", "ao", "r"] and wi > 0 and words[wi - 1][0] == "warning":
                for k in range(6):
                    rules[s0 + k] = (f"for:{k:02d}", {for_seq[k]}, k > 0)
            elif wi == 0 and w == "the" and ph == ["dh", "ix"] and len(words) > 1 and words[1][0] == "national":
                for k in range(4):
                    rules[s0 + k] = (f"the:{k:02d}", {the_seq[k]}, k > 0)
            elif wi == 1 and w == "national" and words[0][0] == "the" and len(ph) == 6:
                for k in range(12):
                    rules[s0 + k] = (f"nat:{k:02d}", {nat_seq[k]}, k > 0 and nat_seq[k] == nat_seq[k - 1] + 1)
            elif w == "urgent" and len(ph) == 5 and wi + 2 < len(words) and words[wi + 1][0] == "weather":
                for k in range(10):
                    rules[s0 + k] = (f"urg:{k:02d}", {urg_seq[k]}, k > 0 and urg_seq[k] == urg_seq[k - 1] + 1)
            elif w == "weather" and len(ph) == 4 and wi > 0 and words[wi - 1][0] == "urgent":
                for k in range(8):
                    rules[s0 + k] = (f"wea:{k:02d}", {wea_seq[k]}, k > 0)
            elif w == "message" and len(ph) == 5 and wi > 0 and words[wi - 1][0] == "weather":
                for k in range(10):
                    rules[s0 + k] = (f"msg:{k:02d}", {msg_seq[k]}, k > 0)
            elif w in ("thunderstorm", "thunderstorms") and len(ph) >= 10 and ph[:5] == ["th", "ah", "n", "d", "er"]:
                for k, u_want in enumerate(thun_18):
                    rules[s0 + k] = (f"thu:{k:02d}", {u_want}, k > 0 and thun_18[k] == thun_18[k - 1] + 1)
                if w == "thunderstorm":
                    rules[s0 + 18] = ("thu_sg:18", {101462}, True)
                    rules[s0 + 19] = ("thu_sg:19", {101463}, True)
            elif w == "pittsburgh" and len(ph) == 7:
                for k in range(6):
                    rules[s0 + 8 + k] = (f"pit:{k:02d}", {burg_6[k]}, k > 0 and burg_6[k] == burg_6[k - 1] + 1)
            elif w == "louisburg" and len(ph) == 7:
                for k in range(14):
                    rules[s0 + k] = (f"lou:{k:02d}", {lou_14[k]}, k > 0 and lou_14[k] == lou_14[k - 1] + 1)
        return rules

    donna_specs = [
        (t, res_donna)
        for t in [
            "Tornado warning for northern Cook County.",
            "Severe thunderstorm warning for southeastern Putnam County.",
            "Flash flood warning for central Allegheny County.",
            "Tornado warning for southwestern Franklin County.",
            "Winter storm warning for eastern Westmoreland County.",
            "Severe thunderstorm warning for northwestern Dane County.",
            "The National Weather Service in Chicago has issued a severe thunderstorm warning.",
            "The National Weather Service in Pittsburgh has issued a tornado warning.",
            "The National Weather Service in Sullivan has issued a severe thunderstorm warning for Milwaukee County.",
            "The National Weather Service in Cleveland has issued a flash flood warning.",
            "The National Weather Service in Wilmington has issued a winter weather advisory.",
            "Urgent weather message.",
            "Urgent weather message for the following counties in Ohio, Putnam, and Hancock.",
            "Urgent weather message for the following counties in Pennsylvania, Allegheny, and Washington.",
            "The following is an urgent weather message from the National Weather Service.",
            "A severe thunderstorm watch remains in effect until nine PM.",
            "Severe thunderstorms were located along a line from Pittsburgh to Louisburg.",
            "Severe thunderstorms are moving east across Putnam County at forty miles per hour.",
            "Damaging winds and large hail are likely with these severe thunderstorms.",
            "Locations impacted include Pittsburgh, Louisburg, and Putnam.",
            "Heavy rain will spread from Louisburg north toward Pittsburgh this evening.",
            "Travelers between Pittsburgh and Putnam should prepare for delays.",
        ]
    ]

    F_anc, rule_rows = gather_anchors_and_rules(
        voice_dir=ROOT / "en-US/crysmara",
        base_model=tmp_base_s215,
        cache_dir=S2LAB / "additive_cache/donna_v8",
        precomp_dirs=[
            (S2LAB / "swife/donna_b", S2LAB / "tgt/donna_b"),
            (S2LAB / "archive/donna_v8_fe", S2LAB / "archive/donna_v8_tgt"),
        ],
        forbidden_substrings=("<thunderstorm", "<urgent ", "<pittsburgh ", "<louisburg ", "<putnam ", "<national ", "<warning "),
        max_precomp=32,
        uplift_specs=donna_specs,
    )
    tmp_base_s215.unlink(missing_ok=True)

    blk_stay, blk_unit, blk_entry = build_verified_boxes(F_anc, rule_rows)
    append_trees_to_model_txt(base_uncut / "chain/stay.txt", out_dir / "chain/stay.txt", blk_stay)
    append_trees_to_model_txt(base_uncut / "chain/unit.txt", out_dir / "chain/unit.txt", blk_unit)
    append_trees_to_model_txt(base_uncut / "chain/entry.txt", out_dir / "chain/entry.txt", blk_entry)
    append_trees_to_model_txt(base_uncut / "chain/pair.txt", out_dir / "chain/pair.txt", blk_entry)

    print("  Exporting 3 golden parity clips (uncut) and verifying 0-ULP C parity...", flush=True)
    w_json = str(b_uncut["weights"])
    cmd = (
        f"source tom_env.sh && source donna_env.sh && "
        f"export S215_FE={S2LAB}/swife/donna_b S215_TG={S2LAB}/tgt/donna_b S215_CP={S2LAB}/clip_pitch/donna_b "
        f"S215_CLIPS={S2LAB}/donna/clips_b MTCUF_DATA={S2LAB}/donna/voice/mtcuf_data S215_VD={S2LAB}/donna/voice "
        f"S215_DENSE={S2LAB}/dense/donna_cm_b2_alts S215_ACOUSTIC={S2LAB}/donna/voice/acoustic.npy && "
        f"{PY} tom_chain.py --train 230 --dev 24 --test 50 --eval-at 230 --k 300 --lists --targets $S215_TG "
        f"--negs all --max-negs 56 --entry lambdarank --join-net {base_uncut}/jc_net.npz "
        f"--jt --reprice-flat-jt --contour-v3 --f0-gain 1.85 --curve --unit --pair --m-unlisted 20 --p-unlisted 24 "
        f"--target-term --fast --pair-keep 8 --procs 22 --weak-joins 0.0 --breaks --no-diag --no-stock "
        f"--props {out_dir}/props --extra {S2LAB}/archive/donna_v8_fe,{S2LAB}/archive/donna_v8_dense,{S2LAB}/archive/donna_v8_tgt,1.0 "
        f"--extra-skip stay --per-clip 160 --extra-unit-cap 16 "
        f"--load {out_dir}/chain --golden {out_dir}/golden --golden-clips 3 --golden-weights '{w_json}'"
    )
    subprocess.run(["bash", "-lc", cmd], cwd=str(ROOT / "reveng/s215"), check=True, stdout=open(out_dir / "5_golden.log", "w"), stderr=subprocess.STDOUT)
    shutil.copy2(base_uncut / "golden/bundle.npz", out_dir / "golden/bundle.npz")
    subprocess.run([str(PY), "s215_pack.py", "model", str(out_dir / "golden"), str(out_dir / "chain"), str(out_dir / "props"), str(out_dir / "crysmara.s215")],
                   cwd=str(ROOT / "reveng/s215"), check=True)
    subprocess.run([str(PY), "s215_pack.py", "gold", str(out_dir / "golden")], cwd=str(ROOT / "reveng/s215"), check=True)
    golds = sorted((out_dir / "golden").glob("*.gold"))
    chk = subprocess.run([str(CHECK), str(out_dir / "crysmara.s215"), "--fe", str(S2LAB / "swife/donna_b"), *[str(g) for g in golds]],
                         capture_output=True, text=True, check=True)
    (out_dir / "8_check.txt").write_text(chk.stdout)
    print("\n".join(chk.stdout.splitlines()[-8:]), flush=True)

    subprocess.run([str(PY), "s215_pack.py", "model", str(out_cut / "golden"), str(out_dir / "chain"), str(out_dir / "props"), str(out_cut / "crysmara.s215")],
                   cwd=str(ROOT / "reveng/s215"), check=True)
    print(f"  Packed shipping cut model: {out_cut / 'crysmara.s215'} ({(out_cut / 'crysmara.s215').stat().st_size:,} bytes)", flush=True)


if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "both"
    if which in ("tom", "both"):
        build_tom("restored_c6d_add1")
    if which in ("donna", "both"):
        build_donna("donna_v8_add1")
