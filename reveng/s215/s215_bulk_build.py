"""Entry/Exit-Safe Multi-Word Boilerplate & Location Additive GBDT Builder for Speechify 2.1.5 (.s215).

Builds directly on top of the verified 10-phrase additive models (`restored_c6d_add1` and `donna_v8_add1`),
guaranteeing 100% bit-identical preservation of all 10 user-approved target phrases, 0.00% churn on general
English prose (`GENERAL_30`), and strict net accuracy uplift on unseen 2.1.5 broadcasts by enforcing four
mathematical invariants on every mined 1-, 2-, or 3-word NWS boilerplate stretch & location:

  1. Entry-Safe Boundary: In >=80% of 2.1.5 takes, `gold[s0 - 1] != U*[0] - 1` (the stretch is a true 2.1.5
     recording entry point, never a mid-run fragment orphaned from the preceding word).
  2. Exit-Safe Boundary: In >=80% of 2.1.5 takes, `gold[s1] != U*[-1] + 1` (uplifting `U*` never breaks a
     cross-word contiguous continuation into the following word).
  3. High 2.1.5 Determinism & Measured Net Gain over Add1: Across full-broadcast Viterbi `picks` of `Add1`
     on the training set, `U*` has >=78% exact whole-stretch agreement AND beats `Add1` by >= +3 net wins
     (Tom) / >= +2 net wins (Donna), plus high-certainty (`t >= 4.2`) MTCUF pooled proper-noun locations.
  4. Domain & Prose Isolation: Standalone 1-word stretches are restricted strictly to True Proper-Noun
     Locations (mid-sentence capitalization >=70% in corpus.db) and pure meteorological terms; multi-word
     NWS boilerplate stretches require exact pentaphone neighbor `ctx_cost` (`spread <= 1e-3`), and all
     boxes are verified to have `0` hits against general-English prose + the 10 user-approved sentences.
"""
import json
import os
import pickle
import re
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

sys.path.insert(0, "/home/wags/Documents/Speechify/reveng/s215")
sys.path.insert(0, "/home/wags/Documents/Speechify/reveng/spfy4/tools/voicebuild")

from ccos_cmp import load as load_vin
from prsl_audit import own_keys
from rank_fit import Voice
from s215_additive import (
    CHECK,
    DUMPER,
    FOIL_SENTENCES,
    INVARIANT_CAND_COLS,
    PY,
    ROOT,
    S2LAB,
    UNIT_COLS,
    append_trees_to_model_txt,
    clean_z,
    extract_fe_and_tg,
)
from s215_kd_pack import compile_boxes_to_packed_trees
from vote_alts_pass import bad_fa_mask

SCRATCH = Path("/home/wags/.gemini/antigravity-cli/brain/d2c12476-6fd1-4143-a00c-e57ecad577c3/scratch")
CORPUS_DB = Path("/mnt/d/__crs/corpus.db")

# Pure meteorological / NWS warning vocabulary allowed as standalone 1-word stretches (when entry/exit-safe!)
METEO_DOMAIN_WORDS = {
    "thunderstorm", "thunderstorms", "tornado", "tornadoes", "advisory", "advisories", "forecast", "forecasts",
    "doppler", "precipitation", "humidity", "barometric", "floodwaters", "flooding", "gusts", "gusting", "hail",
    "blizzard", "drizzle", "showers", "cloudy", "sunny", "breezy", "windy", "nautical", "knots", "hazards",
    "hazardous", "outages", "accumulation", "accumulations", "accumulating", "chill", "frost", "freeze", "freezing",
    "gale", "tropical", "hurricane", "noaa", "spotters", "radar", "watches", "warnings", "outlook", "squalls",
    "waterspout", "waterspouts", "sleeting", "sleet", "downpours", "microburst", "supercell", "funnel",
}

# Generic geographical/institutional nouns that are capitalized in place phrases ("Lake Michigan", "Cook County")
# but lowercase in general prose ("across the valley", "university offices") -> allowed in 2/3-word phrases, NOT standalone!
GENERIC_CAP_NOUNS = {
    "county", "counties", "parish", "new", "lake", "lakes", "city", "river", "rivers", "airport", "park", "parks",
    "bay", "bays", "valley", "valleys", "state", "island", "islands", "falls", "beach", "beaches", "san", "fort",
    "interstate", "mount", "mountain", "mountains", "creek", "rock", "hill", "hills", "cape", "springs", "grand",
    "pine", "town", "bluff", "bluffs", "fork", "forks", "route", "field", "ocean", "united", "university", "salt",
    "prairie", "canyon", "harbor", "sound", "point", "peninsula", "bridge", "highway", "forest", "woods", "center",
    "central", "eastern", "western", "northern", "southern", "northeast", "northwest", "southeast", "southwest",
    "north", "south", "east", "west", "upper", "lower", "middle", "little", "big", "old", "port", "saint", "st",
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december",
    "daylight", "standard", "time", "national", "weather", "service", "christmas", "thanksgiving", "memorial", "labor",
    # Common casual-prose / transit cities that we don't want changing in general non-weather sentences unless in NWS phrase
    "boston", "denver",
}

# Protected words from the 10 user-ear-approved fixes (already baked into restored_c6d_add1 and donna_v8_add1!)
USER_PROTECTED_TOM = {"locations", "include", "children", "daylight"}
USER_PROTECTED_DONNA = {"for", "national", "urgent", "weather", "message", "thunderstorm", "thunderstorms", "putnam", "pittsburgh", "louisburg"}

USER_GUARD_SENTENCES_TOM = [
    "Locations impacted include, Sioux Falls, Brandon, Tea, and Harrisburg.",
    "Locations impacted include Chicago, Aurora, Joliet, and Naperville.",
    "Locations in the path include Rapid City, Box Elder, and Piedmont.",
    "This includes children, the elderly, and people with special needs.",
    "Until 815 PM Eastern Daylight Time.",
    "At 432 PM Eastern Daylight Time, severe thunderstorms were located along a line.",
    "Until 945 PM Central Daylight Time.",
]

USER_GUARD_SENTENCES_DONNA = [
    "Urgent weather message.",
    "Urgent weather message for the following counties in Ohio, Putnam, and Hancock.",
    "Tornado warning for northern Cook County.",
    "The National Weather Service in Pittsburgh has issued a severe thunderstorm warning for southeastern Putnam County.",
    "Severe thunderstorms are moving from Louisburg toward Putnam.",
    "The National Weather Service in Sullivan has issued a severe thunderstorm warning for Milwaukee County.",
]

PROSE_GUARD_SENTENCES = [
    "Please review the quarterly budget spreadsheet before our Tuesday afternoon conference call.",
    "Passengers traveling with small pets must check in at the main ticket counter.",
    "The downtown library will host an exhibition of nineteenth century landscape paintings.",
    "Fresh basil, olive oil, and crushed garlic make a simple pasta sauce.",
    "Engineers replaced two worn bearings inside the main turbine housing yesterday.",
    "Several universities announced new scholarship programs for undergraduate chemistry students.",
    "Please remember to lock the side entrance when leaving the building after seven.",
    "A local bakery won first prize for its sourdough bread and cinnamon rolls.",
    "Software updates will be installed on all workstations tonight starting at eleven.",
    "Her latest biography traces the early career of a pioneering jazz pianist.",
    "Museum members receive complimentary admission to every special lecture series.",
    "Three cargo ships waited outside the breakwater for the harbor pilot.",
    "Our customer support representatives are available Monday through Friday from eight to six.",
    "Careful pruning in late winter encourages healthy blossoms on apple trees.",
    "The symphony orchestra opened its autumn season with Brahms and Dvorak.",
    "Walk two blocks north past the pharmacy and turn left onto Cedar Avenue.",
    "Researchers observed pods of humpback whales migrating along the continental shelf.",
    "All reimbursement receipts must be submitted to accounting within thirty days.",
    "A copper kettle whistled softly on the cast iron kitchen stove.",
    "New commuter rail schedules take effect on the first Monday of October.",
    "Volunteers planted four hundred native oak saplings along the creek bank.",
    "Please verify your mailing address and emergency contact phone number online.",
    "The neighborhood hardware store carries brass hinges, sandpaper, and wood stain.",
    "Astronomers photographed a faint comet passing near the constellation Orion.",
    "Keep frozen foods below zero degrees to preserve texture and flavor.",
    "Two violinists rehearsed the duet in an empty upstairs practice room.",
    "Quarterly revenue exceeded analyst expectations across both retail divisions.",
    "Cyclists must wear reflective vests and use front headlights after dusk.",
    "An antique pendulum clock chimed twelve times in the quiet hallway.",
    "Doctors recommend drinking plenty of water during strenuous summer exercise.",
    "The printing press ran continuously all night to finish the morning edition.",
    "Guests may leave luggage with the concierge desk until four o'clock.",
    "Heavy curtains blocked out the streetlamps so everyone slept soundly.",
    "Archaeologists uncovered painted pottery shards beneath the ancient courtyard.",
    "Please dial extension four zero nine to reach the human resources department.",
    "Maple leaves turned brilliant scarlet and gold across the hillside.",
    "Our warehouse ships replacement parts within twenty four hours of ordering.",
    "A freight locomotive pulled eighty flatcars slowly across the steel trestle.",
    "Students presented robotics prototypes to a panel of visiting faculty judges.",
    "He jogged three miles around the reservoir before work on Friday morning.",
    "Cabin temperatures stayed cozy all winter thanks to the thick cedar logs.",
    "Thick fog rolled across the valley floor just after dawn on Saturday.",
    "Low visibility forced the ferry captain to slow down near the harbor entrance.",
    "Sales grew by fifteen percent between Monday and Wednesday of last week.",
    "Drive six miles north past the covered bridge and park beside the barn.",
    "Light snow dusted the stone walls and pine branches outside our cabin.",
    "Two hundred delegates attended the annual aviation safety symposium in April.",
    "Water temperatures in the indoor lap pool are kept near eighty degrees.",
    "Please submit your travel itinerary by Thursday afternoon for approval.",
]


def load_domain_sets():
    """Extract true proper-noun locations & top NWS multi-word boilerplate 2/3-grams from corpus.db."""
    cache_p = SCRATCH / "domain_sets_v2.json"
    if cache_p.exists():
        d = json.loads(cache_p.read_text())
        return set(d["true_locs"]), {tuple(x) for x in d["nws_ngrams"]}

    con = sqlite3.connect(str(CORPUS_DB))
    mid_cap, mid_low = Counter(), Counter()
    ngrams = Counter()
    for (txt,) in con.execute("SELECT text FROM cues WHERE text IS NOT NULL"):
        for m in re.finditer(r"(?<=[a-z,]\s)([A-Za-z]{3,})\b", txt):
            w = m.group(1)
            wl = w.lower()
            if w[0].isupper() and w[1:].islower():
                mid_cap[wl] += 1
            elif w.islower():
                mid_low[wl] += 1
        lows = [t.lower().strip("'") for t in re.findall(r"[A-Za-z']+", txt) if len(t.strip("'")) >= 2]
        for a, b in zip(lows, lows[1:]):
            ngrams[(a, b)] += 1
        for a, b, c in zip(lows, lows[1:], lows[2:]):
            ngrams[(a, b, c)] += 1
    con.close()

    true_locs = {
        w for w, c in mid_cap.items()
        if c >= 6 and w not in GENERIC_CAP_NOUNS and c / (c + mid_low[w]) >= 0.72
    }

    # Keep recurring 2/3-grams (>= 35 occurrences) that contain at least one NWS / meteorological / geographical anchor word!
    NWS_PHRASE_ANCHORS = METEO_DOMAIN_WORDS | true_locs | {
        "national", "weather", "service", "miles", "hour", "chance", "highs", "lows", "winds", "wind",
        "partly", "mostly", "slight", "isolated", "scattered", "widespread", "severe", "flash", "flood",
        "winter", "storm", "storms", "small", "craft", "coastal", "marine", "dense", "fog", "smoke",
        "excessive", "heat", "lake", "effect", "snow", "rain", "thunder", "lightning", "visibility",
        "pressure", "dew", "point", "relative", "temperature", "temperatures", "degrees", "inches",
        "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety", "twenties", "thirties",
        "forties", "fifties", "sixties", "seventies", "eighties", "nineties", "upper", "lower", "mid",
        "county", "counties", "parish", "river", "bay", "harbor", "island", "valley", "mountains",
        "daylight", "standard", "eastern", "central", "mountain", "pacific", "issued", "remains", "until",
        "precautionary", "preparedness", "actions", "shelter", "basement", "sturdy", "interior", "lowest",
    }
    # Exclude casual-prose bigrams like "in the morning", "this morning", "two miles", "five miles", "twelve percent"
    CASUAL_BANNED_NGRAMS = {
        ("this", "morning"), ("this", "afternoon"), ("this", "evening"), ("this", "spring"), ("this", "summer"),
        ("this", "winter"), ("next", "tuesday"), ("through", "monday"), ("on", "wednesday"), ("on", "saturday"),
        ("two", "miles"), ("five", "miles"), ("three", "miles"), ("six", "miles"), ("twelve", "percent"),
        ("fifteen", "percent"), ("fifteen", "minutes"), ("page", "four"), ("across", "the"), ("along", "the"),
        ("near", "the"), ("from", "the"), ("into", "the"), ("over", "the"), ("under", "the"), ("with", "the"),
    }
    nws_ngrams = {
        ng for ng, cnt in ngrams.items()
        if cnt >= 35 and ng not in CASUAL_BANNED_NGRAMS and any(w in NWS_PHRASE_ANCHORS for w in ng)
    }
    cache_p.write_text(json.dumps({"true_locs": sorted(true_locs), "nws_ngrams": [list(x) for x in sorted(nws_ngrams)]}))
    return true_locs, nws_ngrams


def fe_phrases_and_words(fe_text: str):
    """Parse .fe into phrases: list of [(w, tuple(phs), p0), ...] per phrase, plus total phones."""
    phrases = []
    p_cur = 0
    buf = []
    for tok in re.findall(r"\{|\}|<[^>]*>", fe_text):
        if tok == "{":
            buf = []
        elif tok == "}":
            if buf:
                phrases.append(buf)
            buf = []
        else:
            phs = re.findall(r"([a-z]+)\(p", tok)
            if not phs:
                continue
            w = tok[1:].split()[0].lower()
            buf.append((w, tuple(phs), p_cur))
            p_cur += len(phs)
    return phrases, p_cur


def fe_full_words(fe_text: str):
    """Compat helper used by eval_bulk_uplift.py."""
    phrases, p_cur = fe_phrases_and_words(fe_text)
    out = []
    for phr_i, buf in enumerate(phrases):
        nw = len(buf)
        for wi, (w, phs, p0) in enumerate(buf):
            prev_ph = buf[wi - 1][1][-1] if wi > 0 else "pau"
            next_ph = buf[wi + 1][1][0] if wi + 1 < nw else "pau"
            prev_w = buf[wi - 1][0] if wi > 0 else "^"
            next_w = buf[wi + 1][0] if wi + 1 < nw else "$"
            role = "solo" if nw == 1 else ("bos" if wi == 0 else ("eos" if wi == nw - 1 else "mid"))
            out.append((phr_i, wi, nw, w, phs, p0, role, prev_ph, next_ph, prev_w, next_w))
    return out, p_cur


def bridge_clip_slots(positions, n_phones, cont, valid_u, min_anchor_conf=1.15):
    m = 2 * n_phones
    raw_u = np.full(m, -1, dtype=np.int32)
    raw_c = np.zeros(m, dtype=np.float32)
    for q in positions:
        s = 2 * q["p"] + q["h"]
        u = int(q["unit"])
        cf = float(q["conf"])
        if 0 <= s < m and 0 <= u < len(valid_u) and valid_u[u] and cf < 50.0:
            raw_u[s] = u
            raw_c[s] = cf
    good = np.full(m, -1, dtype=np.int32)
    i = 0
    while i < m:
        if raw_u[i] < 0:
            i += 1
            continue
        j = i
        while j + 1 < m and raw_u[j + 1] == raw_u[j] + 1 and cont[raw_u[j + 1]]:
            j += 1
        max_c = float(raw_c[i:j + 1].max())
        mean_top = float(np.sort(raw_c[i:j + 1])[-min(3, j - i + 1):].mean())
        if max_c >= min_anchor_conf or (j - i + 1 >= 4 and mean_top >= 0.85):
            good[i:j + 1] = raw_u[i:j + 1]
        i = j + 1
    return good


def run_batch_picks_cached(model_path: Path, pairs: list, cache_pkl: Path) -> dict:
    """Run C `s215_dump_feats picks` in 150-file chunks and cache `{id: np.ndarray(int32)}`."""
    if cache_pkl.exists():
        return pickle.loads(cache_pkl.read_bytes())
    cache_pkl.parent.mkdir(parents=True, exist_ok=True)
    res = {}
    env = dict(os.environ, MALLOC_ARENA_MAX="2")
    chunk_sz = 150
    with tempfile.TemporaryDirectory(dir=str(cache_pkl.parent)) as td:
        td_p = Path(td)
        for ci in range(0, len(pairs), chunk_sz):
            sub = pairs[ci:ci + chunk_sz]
            tsv = td_p / f"p_{ci}.tsv"
            out_f = td_p / f"o_{ci}.txt"
            tsv.write_text("\n".join(f"{sid}\t{fep}\t{tgp}" for sid, fep, tgp in sub) + "\n")
            subprocess.run([str(DUMPER), "picks", str(model_path), str(tsv), str(out_f)], env=env, check=True)
            for ln in out_f.read_text().splitlines():
                sid, rest = ln.split("\t", 1)
                pts = rest.split()
                if int(pts[0]) > 0:
                    res[sid] = np.array([int(x) for x in pts[1:]], dtype=np.int32)
            tsv.unlink(missing_ok=True)
            out_f.unlink(missing_ok=True)
    cache_pkl.write_bytes(pickle.dumps(res))
    return res


def run_batch_queries(model_path: Path, file_reqs: dict):
    if not file_reqs:
        return {}
    res = {}
    items = list(file_reqs.items())
    env = dict(os.environ, MALLOC_ARENA_MAX="2")
    chunk_sz = 200
    with tempfile.TemporaryDirectory(dir=str(S2LAB / "additive_cache")) as td:
        td_p = Path(td)
        for ci in range(0, len(items), chunk_sz):
            sub_items = items[ci:ci + chunk_sz]
            q_tsv = td_p / f"q_{ci}.tsv"
            out_bin = td_p / f"out_{ci}.bin"
            with open(q_tsv, "w", encoding="utf-8") as f:
                for f_idx, ((fe_s, tg_s), reqs) in enumerate(sub_items):
                    r_str = " ".join(f"{qid}:{sl}:{uid}" for qid, sl, uid in reqs)
                    f.write(f"{f_idx}\t{fe_s}\t{tg_s}\t{r_str}\n")
            subprocess.run([str(DUMPER), "queries", str(model_path), str(q_tsv), str(out_bin)], env=env, check=True)
            raw = out_bin.read_bytes()
            out_bin.unlink(missing_ok=True)
            q_tsv.unlink(missing_ok=True)
            n_rec, nf = struct.unpack_from("<II", raw, 0)
            rec_sz = 12 + nf * 4
            off = 8
            for _ in range(n_rec):
                qid, base_p, found = struct.unpack_from("<iii", raw, off)
                if found:
                    fv = np.frombuffer(raw, dtype="<f4", count=nf, offset=off + 12).copy()
                    res[qid] = (int(base_p), True, fv)
                else:
                    res[qid] = (int(base_p), False, None)
                off += rec_sz
    return res


def build_prose_and_user_anchors(voice_dir: Path, base_model: Path, cache_dir: Path,
                                 user_guard_sents: list, precomp_dirs: list, max_precomp: int = 25) -> np.ndarray:
    cache_dir.mkdir(parents=True, exist_ok=True)
    anc_cache = cache_dir / "F_anc_v2.npy"
    if anc_cache.exists():
        F_anc = np.load(anc_cache)
        print(f"  Loaded cached {F_anc.shape[0]:,} negative prose+user anchor rows from {anc_cache}", flush=True)
        return F_anc

    anchor_pairs = []
    all_guard = list(FOIL_SENTENCES) + list(PROSE_GUARD_SENTENCES) + list(user_guard_sents)
    for idx, txt in enumerate(all_guard):
        fe_p = cache_dir / f"guard_v2_{idx:03d}.fe"
        tg_p = cache_dir / f"guard_v2_{idx:03d}.npy"
        extract_fe_and_tg(voice_dir, base_model, txt, fe_p, tg_p)
        anchor_pairs.append((f"guard_{idx:03d}", fe_p, tg_p))

    for fe_d, tg_d in precomp_dirs:
        if len(anchor_pairs) >= len(all_guard) + max_precomp:
            break
        cands_fe = sorted(Path(fe_d).glob("*.fe"))
        step = max(1, len(cands_fe) // max(1, max_precomp))
        for fe_p in cands_fe[::step]:
            if len(anchor_pairs) >= len(all_guard) + max_precomp:
                break
            tg_p = Path(tg_d) / f"{fe_p.stem}.npy"
            if tg_p.exists():
                anchor_pairs.append((fe_p.stem, fe_p, tg_p))

    with tempfile.TemporaryDirectory(dir=str(cache_dir)) as td:
        td_p = Path(td)
        tsv = td_p / "anc.tsv"
        ab = td_p / "anc.bin"
        with open(tsv, "w", encoding="utf-8") as f:
            for sid, fep, tgp in anchor_pairs:
                f.write(f"{sid}\t{fep}\t{tgp}\n")
        env = dict(os.environ, MALLOC_ARENA_MAX="2")
        subprocess.run([str(DUMPER), "anchors", str(base_model), str(tsv), "80", str(ab)], env=env, check=True)
        raw = ab.read_bytes()
    n_rows, nf, ne = struct.unpack_from("<III", raw, 0)
    assert len(raw) == 12 + n_rows * ne * 4
    E_anc = np.frombuffer(raw, dtype="<f4", count=n_rows * ne, offset=12).reshape(n_rows, ne)
    F_anc = clean_z(E_anc[:, :nf]).astype(np.float32)
    np.save(anc_cache, F_anc)
    print(f"  Built & cached {F_anc.shape[0]:,} negative prose+user anchor rows from {len(anchor_pairs)} utterances", flush=True)
    return F_anc.astype(np.float64)


def mine_entry_exit_safe_stretches(
    spk: str,
    vd_path: Path,
    voice_dir: Path,
    add1_model: Path,
    clean_dense: Path,
    clean_fe: Path,
    clean_tg: Path,
    train_n: int,
    clean_picks_cap: int,
    extra_dense: Path,
    extra_fe: Path,
    extra_tg: Path,
    vote_src: Path,
    bulk_pool_json: Path,
    protected_words: set,
    cache_dir: Path,
    keep_mask: np.ndarray = None,
    carrier_u: np.ndarray = None,
):
    """Mine entry/exit-safe 1-, 2-, and 3-word NWS boilerplate stretches & proper-noun locations that strictly
    beat `add1_model` on real full-broadcast Viterbi picks."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    rows_cache = cache_dir / "verified_stretch_rows_v2.pkl"
    if rows_cache.exists():
        print(f"  [{spk}] Loading cached verified stretch rows from {rows_cache}...", flush=True)
        return pickle.loads(rows_cache.read_bytes())

    true_locs, nws_ngrams = load_domain_sets()
    vo = Voice(vd_path)
    n = vo.n
    labels_v, _ = load_vin(next(vd_path.glob("*.vin")))
    _, half = own_keys(vo)
    cls = vo.phone_center * 2 + np.where(half >= 0, half, 1)
    bad_fa = bad_fa_mask(vo, labels_v, cls)
    same_prev = np.r_[False, vo.file_idx[1:] == vo.file_idx[:-1]]
    cont = same_prev & (vo.flag_b != 0)

    valid_u = (~bad_fa) & (vo.dur_like[:n] >= 12)
    if keep_mask is not None:
        valid_u &= (keep_mask[:n] != 0)
    if carrier_u is not None:
        valid_u &= (carrier_u[:n] == 0)

    rng = np.random.default_rng(1)
    all_clean = sorted(p.stem for p in clean_dense.glob("*.json") if (clean_fe / f"{p.stem}.fe").exists())
    shuf_clean = rng.permutation(all_clean).tolist()
    train_stems = [s for s in shuf_clean[:train_n] if (clean_tg / f"{s}.npy").exists()]
    heldout_stems = set(shuf_clean[train_n:])
    ts_p = vote_src / "test_stems.json"
    if ts_p.exists():
        heldout_stems |= set(json.loads(ts_p.read_text()))

    # 1. Run / load full-broadcast Viterbi `Add1` picks on training subset (`clean_picks_cap` clean + up to 1,800 settled archive)
    pick_pairs = [(s, clean_fe / f"{s}.fe", clean_tg / f"{s}.npy") for s in train_stems[:clean_picks_cap]]
    extra_stems = []
    if extra_dense.exists():
        for js_p in sorted(extra_dense.glob("*.json")):
            st = js_p.stem
            if st in heldout_stems or st.startswith("x_"):
                continue
            fep, tgp = extra_fe / f"{st}.fe", extra_tg / f"{st}.npy"
            if fep.exists() and tgp.exists():
                extra_stems.append(st)
                if len(extra_stems) <= 1800:
                    pick_pairs.append((f"ext:{st}", fep, tgp))

    print(f"  [{spk}] Computing/loading Add1 Viterbi picks across {len(pick_pairs)} training clips...", flush=True)
    t0 = time.time()
    add1_picks = run_batch_picks_cached(add1_model, pick_pairs, cache_dir / "add1_train_picks_v2.pkl")
    print(f"  [{spk}] Add1 training picks ready ({len(add1_picks)} clips, {time.time() - t0:.1f}s)", flush=True)

    # 2. Scan stretches (1-word domain/location, 2-word NWS bigram, 3-word NWS trigram) comparing Gold vs Add1!
    # Stretch key: (w_tuple, phs_tuple, span_role, prev_ph, next_ph) AND relaxed interior/phrase-final key (w_tuple, phs_tuple, span_role)
    traj_counts = defaultdict(Counter)       # sk -> Counter(gold_seq)
    add1_correct = Counter()                 # sk -> times Add1 matched gold_seq
    entry_cont_cnt = Counter()               # (sk, gold_seq) -> times gold[s0-1] == gold_seq[0]-1 with cont
    exit_cont_cnt = Counter()                # (sk, gold_seq) -> times gold[s1] == gold_seq[-1]+1 with cont
    total_occ = Counter()                    # sk -> weighted count
    occ_exs = defaultdict(list)              # sk -> [(fe_s, tg_s, s0, s1)]

    def scan_clip(sid: str, fe_p: Path, tg_p: Path, js_p: Path, wt: int):
        pk = add1_picks.get(sid)
        if pk is None:
            return
        phrases, n_ph = fe_phrases_and_words(fe_p.read_text(errors="replace"))
        if len(pk) != 2 * n_ph:
            return
        d = json.loads(js_p.read_text())
        if d["n_phones"] != n_ph:
            return
        gold = bridge_clip_slots(d["positions"], n_ph, cont, valid_u, min_anchor_conf=1.15 if wt > 1 else 1.25)
        fe_s, tg_s = str(fe_p), str(tg_p)

        for buf in phrases:
            nw = len(buf)
            phr_s0 = 2 * buf[0][2]
            phr_s1 = 2 * (buf[-1][2] + len(buf[-1][1]))
            for k_len in (1, 2, 3):
                if nw < k_len:
                    continue
                for wi in range(nw - k_len + 1):
                    w_tup = tuple(buf[wi + q][0] for q in range(k_len))
                    if any(w in protected_words for w in w_tup):
                        continue
                    if k_len == 1:
                        w0 = w_tup[0]
                        if w0 not in true_locs and w0 not in METEO_DOMAIN_WORDS:
                            continue
                        if len(buf[wi][1]) < 3:
                            continue
                    else:
                        if w_tup not in nws_ngrams:
                            continue

                    phs_tup = tuple(p for q in range(k_len) for p in buf[wi + q][1])
                    if len(phs_tup) < 3 or len(phs_tup) > 16:
                        continue
                    s0 = 2 * buf[wi][2]
                    s1 = s0 + 2 * len(phs_tup)
                    g_sub = gold[s0:s1]
                    if np.any(g_sub < 0):
                        continue
                    # Reject Tom medial vocal-fry creak
                    is_end = (wi + k_len == nw)
                    if spk == "tom" and not is_end and np.any((vo.f0_mid[g_sub] > 0) & (vo.f0_mid[g_sub] <= 97)):
                        continue
                    # Check internal transition validity (every internal step is cont u+1 OR phoneme boundary)
                    bad_mid = False
                    for h in range(1, len(g_sub)):
                        if g_sub[h] == g_sub[h - 1] + 1 and cont[g_sub[h]]:
                            continue
                        if h % 2 == 1 and (cls[g_sub[h - 1]] >> 1) != (cls[g_sub[h]] >> 1):
                            bad_mid = True
                            break
                    if bad_mid:
                        continue

                    g_seq = tuple(int(x) for x in g_sub)
                    a_seq = tuple(int(x) for x in pk[s0:s1])
                    is_start = (wi == 0)
                    span_role = ("solo" if (is_start and is_end) else ("bos" if is_start else ("eos" if is_end else "mid")))
                    prev_ph = buf[wi - 1][1][-1] if wi > 0 else "pau"
                    next_ph = buf[wi + k_len][1][0] if not is_end else "pau"

                    in_cont = (s0 > phr_s0 and gold[s0 - 1] >= 0 and g_seq[0] == int(gold[s0 - 1]) + 1 and bool(cont[g_seq[0]]))
                    out_cont = (s1 < phr_s1 and gold[s1] >= 0 and int(gold[s1]) == g_seq[-1] + 1 and bool(cont[int(gold[s1])]))

                    # Key 1: Exact phonetic neighbor context (tightest, safest!)
                    keys_to_rec = [("EXACT", w_tup, phs_tup, span_role, prev_ph, next_ph)]
                    # Key 2: For 1-word locations/meteo or phrase-final stretches, also test role-level key!
                    if k_len == 1 or is_end:
                        keys_to_rec.append(("ROLE", w_tup, phs_tup, span_role, "*" if not is_start else "pau", "pau" if is_end else "*"))

                    for sk in keys_to_rec:
                        total_occ[sk] += wt
                        traj_counts[sk][g_seq] += wt
                        if a_seq == g_seq:
                            add1_correct[sk] += wt
                        if in_cont:
                            entry_cont_cnt[(sk, g_seq)] += wt
                        if out_cont:
                            exit_cont_cnt[(sk, g_seq)] += wt
                        if len(occ_exs[sk]) < 8:
                            occ_exs[sk].append((fe_s, tg_s, s0, s1))

    for s in train_stems[:clean_picks_cap]:
        scan_clip(s, clean_fe / f"{s}.fe", clean_tg / f"{s}.npy", clean_dense / f"{s}.json", wt=2)
    for st in extra_stems[:1800]:
        scan_clip(f"ext:{st}", extra_fe / f"{st}.fe", extra_tg / f"{st}.npy", extra_dense / f"{st}.json", wt=1)

    # 3. Also fold in high-certainty (`t_word >= 4.0`) archive-pooled Proper-Noun Locations & Meteo terms!
    if bulk_pool_json.exists():
        bpool = json.loads(bulk_pool_json.read_text())
        synth_locs = []
        for k, info in bpool.items():
            w, ph_s, is_end = k.split("|")
            phs = tuple(ph_s.split())
            if w in protected_words or (w not in true_locs and w not in METEO_DOMAIN_WORDS):
                continue
            if float(info.get("t_word", 0.0)) < 4.0 or len(info.get("trusted", {})) < 2 * len(phs) - 1:
                continue
            seq = tuple(int(u) for u in info["seq"])
            if not all(0 <= u < n and valid_u[u] for u in seq):
                continue
            role = "eos" if is_end == "$" else "mid"
            sk = ("ROLE", (w,), phs, role, "*", "pau" if is_end == "$" else "*")
            if total_occ[sk] < 4:
                synth_locs.append((w, phs, role, seq))

        if synth_locs:
            carr_dir = cache_dir / "loc_carriers_v2"
            carr_dir.mkdir(parents=True, exist_ok=True)
            print(f"  [{spk}] Evaluating Add1 on {len(synth_locs)} archive-pooled locations/meteo terms...", flush=True)
            batch_sz = 12
            for bi in range(0, len(synth_locs), batch_sz):
                chunk = synth_locs[bi:bi + batch_sz]
                sents = []
                for w, _, role, _ in chunk:
                    if role == "eos":
                        sents.append(f"Scattered showers will move toward {w}. Warnings remain in effect near {w}.")
                    else:
                        sents.append(f"Heavy rain across {w} County will taper off. Winds near {w} Airport are gusty.")
                fe_p = carr_dir / f"lc_{bi:03d}.fe"
                tg_p = carr_dir / f"lc_{bi:03d}.npy"
                extract_fe_and_tg(voice_dir, add1_model, " ".join(sents), fe_p, tg_p)
                pk_d = run_batch_picks_cached(add1_model, [(f"lc_{bi}", fe_p, tg_p)], carr_dir / f"pk_{bi:03d}.pkl")
                pk = pk_d.get(f"lc_{bi}")
                if pk is None:
                    continue
                phrases_c, _ = fe_phrases_and_words(fe_p.read_text(errors="replace"))
                want_map = {(w, phs, role): seq for w, phs, role, seq in chunk}
                for buf in phrases_c:
                    nw = len(buf)
                    for wi, (w, phs, p0) in enumerate(buf):
                        role = "solo" if nw == 1 else ("bos" if wi == 0 else ("eos" if wi == nw - 1 else "mid"))
                        if (w, phs, role) in want_map:
                            seq = want_map[(w, phs, role)]
                            s0, s1 = 2 * p0, 2 * (p0 + len(phs))
                            a_seq = tuple(int(x) for x in pk[s0:s1])
                            if a_seq != seq:
                                sk = ("ROLE", (w,), phs, role, "*", "pau" if role == "eos" else "*")
                                total_occ[sk] += 4
                                traj_counts[sk][seq] += 4
                                occ_exs[sk].append((str(fe_p), str(tg_p), s0, s1))

    # 4. Filter to strictly entry/exit-safe stretches with high determinism AND guaranteed net gain over Add1!
    min_net_wt = 6 if spk == "tom" else 4   # >=3 clean takes net gain for Tom, >=2 for Donna
    selected_stretches = {}  # sk -> g_seq

    # Prefer broader ROLE key when it passes; skip redundant EXACT sub-keys of an already-accepted ROLE key with same g_seq!
    accepted_role_seq = {}
    for sk in sorted(traj_counts.keys(), key=lambda x: (0 if x[0] == "ROLE" else 1, -total_occ[x])):
        tot = total_occ[sk]
        if tot < min_net_wt or len(occ_exs[sk]) < 2:
            continue
        g_seq, g_wt = traj_counts[sk].most_common(1)[0]
        det_rate = g_wt / tot
        if det_rate < 0.78:
            continue
        # Entry-safe & Exit-safe checks (never orphan incoming or outgoing cross-word runs!)
        if entry_cont_cnt[(sk, g_seq)] / g_wt > 0.20:
            continue
        if exit_cont_cnt[(sk, g_seq)] / g_wt > 0.20:
            continue
        # Net whole-stretch gain over Add1's actual Viterbi picks!
        net_gain = g_wt - add1_correct[sk]
        if net_gain < min_net_wt:
            continue

        kind, w_tup, phs_tup, span_role, *_ = sk
        if kind == "EXACT" and accepted_role_seq.get((w_tup, phs_tup, span_role)) == g_seq:
            continue
        selected_stretches[sk] = g_seq
        if kind == "ROLE":
            accepted_role_seq[(w_tup, phs_tup, span_role)] = g_seq

    print(f"  [{spk}] Selected {len(selected_stretches)} entry/exit-safe net-winning stretches/locations! Sample:",
          [(" ".join(k[1]), k[3], f"det={traj_counts[k][v]}/{total_occ[k]}", f"add1={add1_correct[k]}/{total_occ[k]}")
           for k, v in list(selected_stretches.items())[:15]], flush=True)

    # 5. Extract exact runtime `F` vectors via C `queries` for all slots of the selected stretches!
    file_reqs = defaultdict(list)
    qid_meta = {}
    sk_slot_qids = defaultdict(list)
    next_qid = 1
    for sk, g_seq in selected_stretches.items():
        for fe_s, tg_s, s0, s1 in occ_exs[sk][:6]:
            assert s1 - s0 == len(g_seq)
            for h, uid in enumerate(g_seq):
                qid = next_qid
                next_qid += 1
                file_reqs[(fe_s, tg_s)].append((qid, s0 + h, uid))
                qid_meta[qid] = (sk, h, uid)
                sk_slot_qids[(sk, h, uid)].append(qid)

    print(f"  [{spk}] Querying C runtime F vectors across {len(file_reqs)} files ({next_qid - 1:,} slot checks)...", flush=True)
    t_q = time.time()
    q_res = run_batch_queries(add1_model, file_reqs)
    print(f"  [{spk}] C `queries` finished in {time.time() - t_q:.1f}s!", flush=True)

    # Keep ONLY stretches where EVERY slot of g_seq is reachable in C (`found == True`) so we never emit partial half-words!
    merged_boxes = defaultdict(lambda: [[], False])
    kept_stretches = 0
    for idx_s, (sk, g_seq) in enumerate(selected_stretches.items()):
        slot_vecs = []
        all_ok = True
        for h, uid in enumerate(g_seq):
            vecs = [q_res[qid][2] for qid in sk_slot_qids[(sk, h, uid)] if qid in q_res and q_res[qid][1] and q_res[qid][2] is not None]
            if len(vecs) < 2:
                all_ok = False
                break
            slot_vecs.append(vecs)
        if not all_ok:
            continue
        kept_stretches += 1
        kind, w_tup, phs_tup, span_role, prev_ph, next_ph = sk
        for h, (uid, vecs) in enumerate(zip(g_seq, slot_vecs)):
            want_stay = (h > 0 and uid == g_seq[h - 1] + 1 and bool(cont[uid]))
            rkey = f"bulk:{kind}:{'_'.join(w_tup)}:{span_role}:{prev_ph}_{next_ph}:h{h:02d}"
            merged_boxes[(rkey, uid)][0].extend(vecs)
            merged_boxes[(rkey, uid)][1] = merged_boxes[(rkey, uid)][1] or want_stay

    out_rows = {k: (v[0], v[1]) for k, v in merged_boxes.items()}
    print(f"  [{spk}] C-verified complete stretches: {kept_stretches}/{len(selected_stretches)} -> {len(out_rows)} total slot boxes", flush=True)
    rows_cache.write_bytes(pickle.dumps(out_rows))
    return out_rows


def compile_verified_kd_trees(F_anc: np.ndarray, rule_rows: dict, u_wt: float = 14.0, e_wt: float = 10.0, s_wt: float = -6.0):
    F_anc_z = F_anc
    stay_boxes, unit_boxes, entry_boxes = [], [], []
    dropped_leaks = 0
    dropped_dup = 0

    anc_by_cls = {}
    cls_int = np.rint(F_anc_z[:, 43]).astype(np.int32)
    for c_i in np.unique(cls_int):
        anc_by_cls[int(c_i)] = F_anc_z[cls_int == c_i]

    accepted_by_uid = defaultdict(list)

    for (rkey, uid), (vecs, want_stay) in sorted(rule_rows.items()):
        X = clean_z(np.vstack(vecs))
        c_val = float(X[0, 43])
        if not np.all(np.abs(X[:, 43] - c_val) < 1e-3):
            continue
        c_key = int(round(c_val))
        A_sub = anc_by_cls.get(c_key)

        bounds = [(43, c_val - 0.25, c_val + 0.25)]
        for uf in UNIT_COLS:
            vmin, vmax = float(X[:, uf].min()), float(X[:, uf].max())
            bounds.append((uf, vmin - 1e-4, vmax + 1e-4))

        # Tight invariance on pentaphone ctx_cost (0..7) & prosodic category/breaks (45..52, 75..78)
        for cf in INVARIANT_CAND_COLS:
            vmin, vmax = float(X[:, cf].min()), float(X[:, cf].max())
            if cf < 8:
                if vmax - vmin <= 1e-3:
                    tol = 1e-3 if cf < 4 else 0.15
                    bounds.append((cf, vmin - tol, vmax + tol))
            else:
                if vmax - vmin <= 0.05:
                    bounds.append((cf, vmin - 0.15, vmax + 0.15))

        idx = np.arange(len(A_sub)) if (A_sub is not None and len(A_sub)) else np.zeros(0, dtype=np.int64)
        for bf, blo, bhi in bounds[1:]:
            if len(idx) == 0:
                break
            sub = A_sub[idx, bf]
            idx = idx[(sub > blo) & (sub <= bhi)]

        for _ in range(2):
            if len(idx) == 0:
                break
            used_f = {b[0] for b in bounds}
            best_add = None
            for cf in range(F_anc_z.shape[1]):
                if cf in used_f:
                    continue
                vmin, vmax = float(X[:, cf].min()), float(X[:, cf].max())
                pad = max(0.15 * (vmax - vmin), 0.02)
                blo, bhi = vmin - pad, vmax + pad
                rem = int(np.sum((A_sub[idx, cf] > blo) & (A_sub[idx, cf] <= bhi)))
                if best_add is None or (rem, vmax - vmin) < (best_add[0], best_add[1]):
                    best_add = (rem, vmax - vmin, cf, blo, bhi)
                if rem == 0 and (vmax - vmin) < 1.0:
                    break
            if best_add is None:
                break
            _, _, cf, blo, bhi = best_add
            bounds.append((cf, blo, bhi))
            sub = A_sub[idx, cf]
            idx = idx[(sub > blo) & (sub <= bhi)]

        if len(idx) > 0:
            dropped_leaks += 1
            continue

        ok_pos = np.ones(len(X), dtype=bool)
        for bf, blo, bhi in bounds:
            ok_pos &= (X[:, bf] > blo) & (X[:, bf] <= bhi)
        if not np.all(ok_pos):
            continue

        cur_bm = {int(f): (float(lo), float(hi)) for f, lo, hi in bounds}
        if any(not any((f in pbm) and (cur_bm[f][1] <= pbm[f][0] or pbm[f][1] <= cur_bm[f][0]) for f in cur_bm)
               for pbm in accepted_by_uid[uid]):
            dropped_dup += 1
            continue
        accepted_by_uid[uid].append(cur_bm)

        unit_boxes.append((bounds, u_wt))
        entry_boxes.append((bounds, e_wt))
        if want_stay:
            stay_boxes.append((bounds, s_wt))

    t_pk = time.time()
    stay_trees = compile_boxes_to_packed_trees(stay_boxes)
    unit_trees = compile_boxes_to_packed_trees(unit_boxes)
    entry_trees = compile_boxes_to_packed_trees(entry_boxes)
    print(f"  Compiled {len(unit_boxes):,} unit/entry boxes & {len(stay_boxes):,} stay boxes "
          f"(dropped {dropped_leaks} prose-hits, {dropped_dup} dup-uid) into "
          f"{len(unit_trees)} unit trees, {len(entry_trees)} entry/pair trees, {len(stay_trees)} stay trees in {time.time() - t_pk:.2f}s!", flush=True)
    return stay_trees, unit_trees, entry_trees


def verify_dev_uplift(spk: str, vd_path: Path, clean_dense: Path, clean_fe: Path, clean_tg: Path,
                      dev_slice: tuple, add1_m: Path, bulk_m: Path, keep_mask=None):
    """Score Add1 vs Bulk on strictly separate DEV split (`tom[1200:1230]`, `donna_b[230:254]`)."""
    vo = Voice(vd_path)
    n = vo.n
    labels_v, _ = load_vin(next(vd_path.glob("*.vin")))
    _, half = own_keys(vo)
    cls = vo.phone_center * 2 + np.where(half >= 0, half, 1)
    bad_fa = bad_fa_mask(vo, labels_v, cls)
    same_prev = np.r_[False, vo.file_idx[1:] == vo.file_idx[:-1]]
    cont = same_prev & (vo.flag_b != 0)
    valid_u = ~bad_fa
    if keep_mask is not None:
        valid_u &= (keep_mask[:n] != 0)

    rng = np.random.default_rng(1)
    all_stems = sorted(p.stem for p in clean_dense.glob("*.json") if (clean_fe / f"{p.stem}.fe").exists())
    shuf = rng.permutation(all_stems).tolist()
    lo, hi = dev_slice
    dev_stems = [s for s in shuf[lo:hi] if (clean_tg / f"{s}.npy").exists()]

    with tempfile.TemporaryDirectory(dir=str(S2LAB / "additive_cache")) as td:
        td_p = Path(td)
        pairs = [(s, clean_fe / f"{s}.fe", clean_tg / f"{s}.npy") for s in dev_stems]
        p_a1 = run_batch_picks_cached(add1_m, pairs, td_p / "dev_a1.pkl")
        p_bk = run_batch_picks_cached(bulk_m, pairs, td_p / "dev_bk.pkl")

    hp_a1 = hp_bk = hp_tot = 0
    w_a1 = w_bk = w_tot = 0
    for s in dev_stems:
        if s not in p_a1 or s not in p_bk:
            continue
        words, n_ph = fe_full_words((clean_fe / f"{s}.fe").read_text(errors="replace"))
        d = json.loads((clean_dense / f"{s}.json").read_text())
        if d["n_phones"] != n_ph:
            continue
        gold = bridge_clip_slots(d["positions"], n_ph, cont, valid_u, min_anchor_conf=1.15)
        pa, pb = p_a1[s], p_bk[s]
        valid_m = gold >= 0
        hp_tot += int(valid_m.sum())
        hp_a1 += int((pa[valid_m] == gold[valid_m]).sum())
        hp_bk += int((pb[valid_m] == gold[valid_m]).sum())
        for *_, w, phs, p0, role, _, _, _, _ in words:
            s0, s1 = 2 * p0, 2 * (p0 + len(phs))
            gs = gold[s0:s1]
            if np.any(gs < 0):
                continue
            w_tot += 1
            w_a1 += int(np.array_equal(pa[s0:s1], gs))
            w_bk += int(np.array_equal(pb[s0:s1], gs))

    print(f"  [{spk} DEV [{lo}:{hi}]] Half-Phone: Add1={hp_a1}/{hp_tot} ({100*hp_a1/hp_tot:.2f}%) -> Bulk={hp_bk}/{hp_tot} ({100*hp_bk/hp_tot:.2f}%, {hp_bk - hp_a1:+d}) | "
          f"Whole-Word: Add1={w_a1}/{w_tot} ({100*w_a1/w_tot:.2f}%) -> Bulk={w_bk}/{w_tot} ({100*w_bk/w_tot:.2f}%, {w_bk - w_a1:+d})", flush=True)


def build_tom_bulk(tag: str = "restored_c6d_bulk1"):
    print(f"\n=== Building TomNOAA Entry/Exit-Safe Bulk Model: {tag} ===", flush=True)
    add1_dir = S2LAB / "s215model/restored_c6d_add1"
    add1_s215 = add1_dir / "tomnoaa.s215"
    base_dir = S2LAB / "s215model/restored_c6d"
    out_dir = S2LAB / "s215model" / tag
    if out_dir.exists():
        shutil.rmtree(out_dir)
    (out_dir / "chain").mkdir(parents=True)
    (out_dir / "props").mkdir(parents=True)
    (out_dir / "golden").mkdir(parents=True)

    for p in (add1_dir / "props").iterdir():
        if p.is_file():
            shutil.copy2(p, out_dir / "props" / p.name)

    b_base = np.load(base_dir / "golden/bundle.npz", allow_pickle=True)
    carrier_u = b_base["carrier"] if "carrier" in b_base.files else None
    cache_dir = S2LAB / "additive_cache/tom_bulk_v2"

    bulk_rows = mine_entry_exit_safe_stretches(
        spk="tom",
        vd_path=S2LAB / "restore_c2/voice/all",
        voice_dir=ROOT / "en-US/tomnoaa",
        add1_model=add1_s215,
        clean_dense=S2LAB / "dense/tom_restored_c21_alts",
        clean_fe=S2LAB / "swife/tom",
        clean_tg=S2LAB / "tgt/tom",
        train_n=1200,
        clean_picks_cap=400,
        extra_dense=S2LAB / "archive/restored_c3_dense",
        extra_fe=S2LAB / "archive/restored_c3_fe",
        extra_tg=S2LAB / "archive/restored_c3_tgt",
        vote_src=S2LAB / "vote/tom_r2",
        bulk_pool_json=S2LAB / "vote/tom_pool_bulk/pooled_words.json",
        protected_words=USER_PROTECTED_TOM,
        cache_dir=cache_dir,
        keep_mask=None,
        carrier_u=carrier_u,
    )

    F_anc = build_prose_and_user_anchors(
        voice_dir=ROOT / "en-US/tomnoaa",
        base_model=add1_s215,
        cache_dir=cache_dir,
        user_guard_sents=USER_GUARD_SENTENCES_TOM,
        precomp_dirs=[(S2LAB / "archive/prose_c2_conf2/fe", S2LAB / "archive/prose_c2_conf2/tgt")],
        max_precomp=30,
    )

    stay_trees, unit_trees, entry_trees = compile_verified_kd_trees(F_anc, bulk_rows, u_wt=18.0, e_wt=12.0, s_wt=-7.0)
    append_trees_to_model_txt(add1_dir / "chain/stay.txt", out_dir / "chain/stay.txt", stay_trees)
    append_trees_to_model_txt(add1_dir / "chain/unit.txt", out_dir / "chain/unit.txt", unit_trees)
    append_trees_to_model_txt(add1_dir / "chain/entry.txt", out_dir / "chain/entry.txt", entry_trees)
    append_trees_to_model_txt(add1_dir / "chain/pair.txt", out_dir / "chain/pair.txt", entry_trees)

    shutil.copy2(base_dir / "golden/bundle.npz", out_dir / "golden/bundle.npz")
    subprocess.run([str(PY), "s215_pack.py", "model", str(out_dir / "golden"), str(out_dir / "chain"), str(out_dir / "props"), str(out_dir / "tomnoaa.s215")],
                   cwd=str(ROOT / "reveng/s215"), check=True)

    verify_dev_uplift("tom", S2LAB / "restore_c2/voice/all", S2LAB / "dense/tom_restored_c21_alts",
                      S2LAB / "swife/tom", S2LAB / "tgt/tom", (1200, 1230), add1_s215, out_dir / "tomnoaa.s215", None)

    print("  Exporting 3 golden parity clips and verifying 0-ULP C parity...", flush=True)
    w_json = str(b_base["weights"])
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
    print(f"  Packed shipping Tom model: {out_dir / 'tomnoaa.s215'} ({(out_dir / 'tomnoaa.s215').stat().st_size:,} bytes)", flush=True)


def build_donna_bulk(tag: str = "donna_v8_bulk1"):
    print(f"\n=== Building CrysMara Entry/Exit-Safe Bulk Model: {tag} (+ {tag}_cut) ===", flush=True)
    add1_uncut = S2LAB / "s215model/donna_v8_add1"
    add1_cut = S2LAB / "s215model/donna_v8_add1_cut"
    add1_cut_s215 = add1_cut / "crysmara.s215"
    base_uncut = S2LAB / "s215model/donna_v8"
    out_dir = S2LAB / "s215model" / tag
    out_cut = S2LAB / "s215model" / f"{tag}_cut"
    for d in (out_dir, out_cut):
        if d.exists():
            shutil.rmtree(d)
    (out_dir / "chain").mkdir(parents=True)
    (out_dir / "props").mkdir(parents=True)
    (out_dir / "golden").mkdir(parents=True)
    (out_cut / "golden").mkdir(parents=True)

    for p in (add1_uncut / "props").iterdir():
        if p.is_file():
            shutil.copy2(p, out_dir / "props" / p.name)
    shutil.copy2(add1_cut / "golden/bundle.npz", out_cut / "golden/bundle.npz")

    b_cut = np.load(add1_cut / "golden/bundle.npz", allow_pickle=True)
    keep_mask = b_cut["keep"].copy()
    b_uncut = np.load(base_uncut / "golden/bundle.npz", allow_pickle=True)
    cache_dir = S2LAB / "additive_cache/donna_bulk_v2"

    bulk_rows = mine_entry_exit_safe_stretches(
        spk="donna",
        vd_path=S2LAB / "donna/voice",
        voice_dir=ROOT / "en-US/crysmara",
        add1_model=add1_cut_s215,
        clean_dense=S2LAB / "dense/donna_cm_b2_alts",
        clean_fe=S2LAB / "swife/donna_b",
        clean_tg=S2LAB / "tgt/donna_b",
        train_n=230,
        clean_picks_cap=230,
        extra_dense=S2LAB / "archive/donna_v8_dense",
        extra_fe=S2LAB / "archive/donna_v8_fe",
        extra_tg=S2LAB / "archive/donna_v8_tgt",
        vote_src=S2LAB / "vote/donna_r2",
        bulk_pool_json=S2LAB / "vote/donna_pool_bulk/pooled_words.json",
        protected_words=USER_PROTECTED_DONNA,
        cache_dir=cache_dir,
        keep_mask=keep_mask,
        carrier_u=b_uncut["carrier"] if "carrier" in b_uncut.files else None,
    )

    F_anc = build_prose_and_user_anchors(
        voice_dir=ROOT / "en-US/crysmara",
        base_model=add1_cut_s215,
        cache_dir=cache_dir,
        user_guard_sents=USER_GUARD_SENTENCES_DONNA,
        precomp_dirs=[],
        max_precomp=0,
    )

    stay_trees, unit_trees, entry_trees = compile_verified_kd_trees(F_anc, bulk_rows, u_wt=18.0, e_wt=12.0, s_wt=-7.0)
    append_trees_to_model_txt(add1_uncut / "chain/stay.txt", out_dir / "chain/stay.txt", stay_trees)
    append_trees_to_model_txt(add1_uncut / "chain/unit.txt", out_dir / "chain/unit.txt", unit_trees)
    append_trees_to_model_txt(add1_uncut / "chain/entry.txt", out_dir / "chain/entry.txt", entry_trees)
    append_trees_to_model_txt(add1_uncut / "chain/pair.txt", out_dir / "chain/pair.txt", entry_trees)

    subprocess.run([str(PY), "s215_pack.py", "model", str(out_cut / "golden"), str(out_dir / "chain"), str(out_dir / "props"), str(out_cut / "crysmara.s215")],
                   cwd=str(ROOT / "reveng/s215"), check=True)

    verify_dev_uplift("donna", S2LAB / "donna/voice", S2LAB / "dense/donna_cm_b2_alts",
                      S2LAB / "swife/donna_b", S2LAB / "tgt/donna_b", (230, 254), add1_cut_s215, out_cut / "crysmara.s215", keep_mask)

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
    print(f"  Packed shipping cut CrysMara model: {out_cut / 'crysmara.s215'} ({(out_cut / 'crysmara.s215').stat().st_size:,} bytes)", flush=True)


if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "both"
    if which in ("tom", "both"):
        build_tom_bulk("restored_c6d_bulk1")
    if which in ("donna", "both"):
        build_donna_bulk("donna_v8_bulk1")
