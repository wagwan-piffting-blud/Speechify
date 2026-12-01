#!/usr/bin/env python3
"""Pick the phrases worth converting Jill -> Donna, and render them ready.

Donna's inventory can join 1,044 of 1,936 ordered phone pairs (53.9%); vendor
jill manages 1,460 (75.4%). The gap worth closing is the 425 pairs jill HAS and
donna does not -- the rest are absent from a shipping voice too, so they are
phonotactically rare and converting for them is wasted GPU.

⭐ THE POINT IS NOT ONLY COVERAGE. A phrase rendered by vendor jill can be
segmented by the ENGINE (`SPFY_UID_DUMP`), so each unit arrives with the phone
the FE asked for and the boundary the engine placed -- exact, by construction.
Donna's own recordings carry ASR labels at ~6.1% phone error with MFA
boundaries at 31 ms p90 against a ~35 ms half-phone. Converted units would be
the most accurately labelled material in the voice, not a patch.

⚠ THE SEGMENTATION ONLY TRANSFERS IF CONVERSION IS TIME-PRESERVING. Measured on
one Applio pair: 17.0910 s in, 17.0800 s out, global lag 0 ms, per-window lag
0 ms across six of seven windows and +5 ms in the last -- so within one 5 ms
frame, no progressive drift. `--emit` writes each phrase's duration so the
`.seg` can be rescaled by the measured ratio afterwards rather than trusted.

⚠ TEXT IS NOT PHONES. The front end rewrites before it speaks (`51` -> "fifty
one", `mph` -> E-M-P-H), so a line that LOOKS like it contains a pair may not
realise it. Every candidate here is scored on the FE's own output, captured by
vb_fecap from the same synth that will render it.

Two phases:

    python vb_rvcplan.py                 # plan: choose the phrases
    python vb_rvcplan.py --emit          # render them + capture segmentation

Output is laid out the way /mnt/d/__crs/voice_clones expects, so rvc_batch.py runs
over it with no arguments beyond the model.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import wave
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import DATA, REPO  # noqa: E402
import vb_vin as V  # noqa: E402
import vb_prsl as P  # noqa: E402
import vb_build1 as B  # noqa: E402
import vb_fe  # noqa: E402
import vb_listen as L  # noqa: E402
import vb_segcap as SC  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

CLONE_ROOT = Path(r"/mnt/d/__crs/voice_clones")
GAP_VOICE = "donnagap"          # rvc_batch.py reads en-US/<voice>/output/...
SCRATCH = Path(r"/home/wags/ctmp/vb_rvcplan")


def phone_names(vin):
    """labl id -> phone name."""
    idx = B.phone_index(vin.get(b"feat"))
    l2f = P.labl_to_feat(vin)
    f2n = {v: k for k, v in idx.items()}
    return {l: f2n.get(f, f"?{f}") for l, f in l2f.items()}


def pairs_of(path):
    """(name-space pair -> count) for one voice, from the unit table."""
    vin = V.Riff(V.read_encoded(path))
    ver, ud = V.unit_version(vin)
    st = V.UNIT_LAYOUT[ver]["size"]
    n = len(ud) // st
    raw = np.frombuffer(ud, dtype=np.uint8, count=n * st).reshape(n, st)
    off = dict((f[0], f[1]) for f in V.UNIT_FIELDS[ver])
    pc = raw[:, off["phone_center"]].astype(np.int64)
    ctx = raw[:, off["phone_ctx"]:off["phone_ctx"] + 4].astype(np.int64)
    nm = phone_names(vin)
    out = Counter()
    for a, b in zip(ctx[:, 1], pc):
        out[(nm.get(int(a), "?"), nm.get(int(b), "?"))] += 1
    for a, b in zip(pc, ctx[:, 2]):
        out[(nm.get(int(a), "?"), nm.get(int(b), "?"))] += 1
    return out, sorted({v for v in nm.values() if not v.startswith("?")})


def targets():
    """Pairs absent from donna but present in jill -- the achievable gap."""
    dpairs, dph = pairs_of(L.VOICES["donnart"] / "donnart.vin")
    jpairs, _ = pairs_of(L.VOICES["jill"] / "jill.vin")
    real = [p for p in dph if p not in ("pau", "xx")]
    want = []
    for a in real:
        for b in real:
            if dpairs.get((a, b), 0) == 0 and jpairs.get((a, b), 0) > 0:
                want.append(((a, b), jpairs[(a, b)]))
    want.sort(key=lambda x: -x[1])
    return [p for p, _c in want], dict(want)


def fe_pairs(fe_path):
    """Ordered phone pairs a rendered line actually realises, per the FE."""
    ph = [p for p in vb_fe.parse_block(
        fe_path.read_text(encoding="utf-8", errors="replace"), keep_pau=True)
        if p is not vb_fe.BREAK]
    return {(ph[i], ph[i + 1]) for i in range(len(ph) - 1)
            if ph[i] != "pau" and ph[i + 1] != "pau"}


def capture_fe(rows, tdir, fedir, workers):
    """Delegate to vb_fecap: it drives the SAME synth that will render."""
    tdir.mkdir(parents=True, exist_ok=True)
    fedir.mkdir(parents=True, exist_ok=True)
    for r in rows:
        p = tdir / f"{r['id']}.txt"
        if not p.is_file():
            p.write_text(r["text"], encoding="utf-8")
    todo = [r for r in rows if not (fedir / f"{r['id']}.fe").is_file()]
    if not todo:
        return
    print(f"  capturing FE for {len(todo):,} lines (this is the slow part)")
    subprocess.run(
        [sys.executable, str(Path(HERE) / "vb_fecap.py"), "--voice", "jill",
         "--dir", str(fedir), "--texts-dir", str(tdir),
         "--workers", str(workers)],
        check=False)


MFA_DICT = Path(r"/home/wags/Documents/MFA/pretrained_models"
                r"/dictionary/english_us_arpa.dict")

# ⚠ MFA ARPAbet IS NOT THE FE's PHONE SET, so this maps one of ours onto every
# ARPA symbol that could reduce to it. It is a SHORTLIST ONLY -- `el`/`en` are
# two ARPA phones, `dx` merges into T, and `ax`/`ix` both come from unstressed
# AH/IH -- so every constructed sentence is afterwards rendered and scored on
# the FE's OWN output, which is the only authority on what gets spoken.
_ARPA_OF = {
    "ax": {"AH"}, "ix": {"IH"}, "dx": {"T", "D"}, "el": {"L"}, "en": {"N"},
    "ah": {"AH"}, "ih": {"IH"}, "t": {"T"}, "d": {"D"}, "l": {"L"},
    "n": {"N"},
}


def jill_pair_words():
    """pair -> words JILL actually says containing it, from her own ckls.

    ⭐ THE DICTIONARY CANNOT REACH THE FE's REDUCED PHONES. `english_us_arpa`
    has no dx, en, el, ix or ax at all -- they are context-driven reductions
    (intervocalic /t/ -> dx, syllabic nasal -> en), so no lookup predicts them
    and pairs like dx->ay or en->t never get a candidate word.

    Jill does have every one of the 425 target pairs, and her `ckls` chunk maps
    unit spans to the WORD TEXT she was recorded saying. So: find her units
    realising a pair, find the word span covering them, and take that word. It
    is guaranteed FE-realisable, because her inventory was built from the FE's
    own output on exactly that text.

    A pair straddling a word boundary comes back as the two words juxtaposed,
    which is the only way cross-word pairs (`k -> dh` = "...ck the...") can be
    produced at all.
    """
    import vb_ckls as CK
    vin = V.Riff(V.read_encoded(L.VOICES["jill"] / "jill.vin"))
    ver, ud = V.unit_version(vin)
    st = V.UNIT_LAYOUT[ver]["size"]
    n = len(ud) // st
    raw = np.frombuffer(ud, dtype=np.uint8, count=n * st).reshape(n, st)
    off = dict((f[0], f[1]) for f in V.UNIT_FIELDS[ver])
    pc = raw[:, off["phone_center"]].astype(np.int64)
    nm = phone_names(vin)

    blob = vin.get(b"ckls")
    if blob is None:
        return {}
    word_at = np.full(n, -1, dtype=np.int64)
    tokens = []
    for gname, recs in CK.decode_ckls(blob):
        if "WORD" not in gname.upper():
            continue
        for tok, ss, se in ((r[0], r[1], r[2]) for r in recs):
            if not tok or not tok.isalpha() or ss > se or se >= n:
                continue
            wi = len(tokens)
            tokens.append(tok.lower())
            word_at[ss:se + 1] = wi

    out = {}
    for u in range(n - 1):
        a, b = nm.get(int(pc[u])), nm.get(int(pc[u + 1]))
        if not a or not b or a in ("pau", "xx") or b in ("pau", "xx"):
            continue
        wa, wb = int(word_at[u]), int(word_at[u + 1])
        if wa < 0 or wb < 0:
            continue
        phrase = tokens[wa] if wa == wb else f"{tokens[wa]} {tokens[wb]}"
        out.setdefault((a, b), set()).add(phrase)
    return {k: sorted(v, key=len)[:4] for k, v in out.items()}


def jill_utterances(min_words=4, max_words=24):
    """Reconstruct what jill was RECORDED saying, from ckls word spans.

    ⭐ STRICTLY BETTER THAN A CARRIER. A constructed "Say <word> again." puts
    the target word in a context the FE never saw, and the reductions it fires
    depend on that context -- which is why 177 pairs still refuse to appear.
    Jill's own utterances are the exact text her units were cut from, so every
    pair she has is realisable by definition, in its native surroundings.

    ckls records (token, span_start, span_end, filename); grouping by filename
    and ordering by span recovers the sentence.
    """
    import vb_ckls as CK
    vin = V.Riff(V.read_encoded(L.VOICES["jill"] / "jill.vin"))
    blob = vin.get(b"ckls")
    if blob is None:
        return []
    by_file = {}
    for gname, recs in CK.decode_ckls(blob):
        if "WORD" not in gname.upper():
            continue
        for tok, ss, _se, fn in recs:
            if tok and fn:
                by_file.setdefault(fn, []).append((ss, tok))
    out = []
    for fn, ws in by_file.items():
        ws.sort()
        toks = [t for _s, t in ws]
        if min_words <= len(toks) <= max_words:
            out.append({"id": f"jill_{fn}", "text": " ".join(toks) + "."})
    return out


def load_words():
    """word -> [ARPA phones], stress stripped. Longest pronunciation wins."""
    out = {}
    if not MFA_DICT.is_file():
        return out
    for line in MFA_DICT.read_text(encoding="utf-8",
                                   errors="replace").splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        w = parts[0].lower()
        if not w.isalpha() or len(w) > 12:
            continue
        ph = [p.rstrip("0123456789").upper() for p in parts[1:]
              if p.rstrip("0123456789").isalpha()]
        if ph and (w not in out or len(ph) > len(out[w])):
            out[w] = ph
    return out


def words_for(pair, words, limit=6):
    """Words whose ARPA could realise `pair` under the FE's reductions."""
    a, b = pair
    sa = _ARPA_OF.get(a, {a.upper()})
    sb = _ARPA_OF.get(b, {b.upper()})
    hits = []
    for w, ph in words.items():
        for i in range(len(ph) - 1):
            if ph[i] in sa and ph[i + 1] in sb:
                hits.append(w)
                break
    hits.sort(key=len)          # shorter words are commoner and cleaner
    return hits[:limit]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--candidates", type=int, default=1500,
                    help="corpus lines to score before choosing")
    ap.add_argument("--construct", action="store_true",
                    help="write carrier sentences for pairs no corpus line "
                         "realises, then VERIFY them through the FE")
    ap.add_argument("--per-sentence", type=int, default=3,
                    help="target words packed into one carrier")
    ap.add_argument("--max-phrases", type=int, default=400)
    ap.add_argument("--min-new", type=int, default=1,
                    help="stop once the best remaining line adds fewer than "
                         "this many uncovered pairs")
    ap.add_argument("--workers", type=int, default=min(24, os.cpu_count() or 4))
    ap.add_argument("--emit", action="store_true",
                    help="render the chosen phrases and capture segmentation")
    ap.add_argument("--out", default=None,
                    help=f"override the emit root (default under {CLONE_ROOT})")
    ap.add_argument("--phrases", default=None,
                    help="skip pair planning and render THIS phrase list "
                         "(vb_phrasegen's data/vb_gap_phrases.json)")
    a = ap.parse_args()

    # ⭐ PHONE COVERAGE IS A DIFFERENT OBJECTIVE FROM PAIR COVERAGE, and the
    # difference is the whole reason this is being retried. The pair-driven
    # plan below selected 191 phrases out of Donna's own weather register and
    # jill's ckls fragments; between them those 24,341 units contain 16 /zh/,
    # 36 /uh/ and 12 /en/ -- they could not fill the holes they were meant to
    # fill, and were measured at 14.3% -> 19.0% word error for displacing real
    # audio instead. `--phrases` renders sentences built for the ABSENT PHONES.
    if a.phrases:
        rows = json.loads(Path(a.phrases).read_text(
            encoding="utf-8"))["rows"]
        chosen = [(r["id"], sum(r.get("phones", {}).values()), []) for r in rows]
        text_of = {r["id"]: r["text"] for r in rows}
        print(f"phrase list: {len(chosen):,} sentences from {a.phrases}")
        tot = Counter()
        for r in rows:
            tot.update(r.get("phones", {}))
        print("  target phones: "
              + "  ".join(f"{k} {v}" for k, v in sorted(tot.items())))
        return emit(a, chosen, text_of) if a.emit else _plan_only()

    want, jcount = targets()
    print(f"target pairs (absent here, present in jill): {len(want):,}")

    rows = json.loads((DATA / "vb_corpus.json").read_text(
        encoding="utf-8"))["rows"]
    # ⚠ Donna speaks PROSE. Keep the register hers and the length inside what
    # RVC handles well; very short clips also lack F0 context.
    cand = [r for r in rows if 6 <= len(r["text"].split()) <= 26]
    rnd = __import__("random").Random(20260813)
    if len(cand) > a.candidates:
        cand = rnd.sample(cand, a.candidates)
    print(f"candidate lines: {len(cand):,} of {len(rows):,} corpus rows")
    # Jill's own recorded sentences, which realise every pair she has.
    utt = jill_utterances()
    if utt:
        if len(utt) > a.candidates:
            utt = rnd.sample(utt, a.candidates)
        cand += utt
        print(f"  + {len(utt):,} of jill's own utterances rebuilt from ckls")

    SCRATCH.mkdir(parents=True, exist_ok=True)
    capture_fe(cand, SCRATCH / "texts", SCRATCH / "fe", a.workers)

    have = {}
    for r in cand:
        p = SCRATCH / "fe" / f"{r['id']}.fe"
        if p.is_file():
            try:
                have[r["id"]] = fe_pairs(p)
            except (OSError, ValueError):
                pass
    print(f"  scored {len(have):,} lines from their FE output")

    text_of = {r["id"]: r["text"] for r in cand}
    need = set(want)
    chosen = []
    while need and len(chosen) < a.max_phrases:
        best, gain = None, 0
        for sid, ps in have.items():
            g = len(ps & need)
            if g > gain:
                best, gain = sid, g
        if best is None or gain < a.min_new:
            break
        chosen.append((best, gain, sorted(have[best] & need)))
        need -= have[best]
        del have[best]

    covered = len(want) - len(need)
    print(f"\nchose {len(chosen):,} phrases covering {covered:,}/{len(want):,} "
          f"target pairs ({100.0*covered/max(len(want),1):.1f}%)")
    if need:
        miss = sorted(need, key=lambda p: -jcount.get(p, 0))
        print(f"  {len(need):,} pairs NOT covered by any corpus line -- these "
              f"need purpose-written sentences:")
        for p in miss[:30]:
            print(f"    {p[0]:>3s} -> {p[1]:<3s}  (jill has {jcount[p]:,})")

    if a.construct and need:
        words = load_words()
        print(f"\nconstructing carriers from {len(words):,} dictionary words")
        # Pack several target words per sentence, then let the FE say which
        # pairs actually came out.
        # ⚠ MOST OF THE REMAINDER IS CROSS-WORD. `k -> dh` is "...ck the...",
        # `l -> dh` "...ll the...", `s -> y` "miss you" -- no single word
        # contains them, so a word-internal search can never cover them. Index
        # by first and last phone and juxtapose two words as well.
        by_first, by_last = {}, {}
        for w, ph in words.items():
            if not ph or len(w) > 9:
                continue
            by_first.setdefault(ph[0], []).append(w)
            by_last.setdefault(ph[-1], []).append(w)
        for k in by_first:
            by_first[k].sort(key=len)
        for k in by_last:
            by_last[k].sort(key=len)

        jw = jill_pair_words()
        print(f"  jill's ckls supplies words for {len(jw):,} pairs")

        pool, seen = [], set()
        for p in sorted(need, key=lambda q: -jcount.get(q, 0)):
            # Her own vocabulary first -- it is the only source that can
            # produce the FE's reduced phones.
            cand_w = [w for w in jw.get(p, []) if w not in seen]
            if cand_w:
                seen.add(cand_w[0])
                pool.append((cand_w[0], p))
                continue
            got = [w for w in words_for(p, words, limit=3) if w not in seen]
            if got:
                seen.add(got[0])
                pool.append((got[0], p))
                continue
            sa = _ARPA_OF.get(p[0], {p[0].upper()})
            sb = _ARPA_OF.get(p[1], {p[1].upper()})
            w1 = next((w for s in sa for w in by_last.get(s, [])[:4]), None)
            w2 = next((w for s in sb for w in by_first.get(s, [])[:4]), None)
            if w1 and w2:
                pool.append((f"{w1} {w2}", p))
        # ⚠ CONTENT-ADDRESSED IDS, NOT POSITIONAL. `gap_0007` used to mean
        # "the 8th carrier this run", so a re-run with a different pool order
        # gave that name to a DIFFERENT sentence -- while render() skips a wav
        # that already exists. The wav on disk stayed the old text and the
        # .seg was captured from the new one: 30 of 193 files shipped a
        # segmentation describing different audio, which the determinism
        # control caught (163/193 byte-identical instead of 193/193).
        # ⚠ THE CARRIER'S SHAPE LEAKS INTO THE PITCH. "Say <word> again." is a
        # short declarative whose final fall sat the target word near the
        # cadence: measured on the converted audio, those 88 files came out at
        # 163.6 Hz against 176.2 Hz for the long corpus lines -- the two
        # populations straddling Donna's 169.6 Hz, 1.29 st apart. Units
        # harvested from both would disagree in pitch at every join, and no
        # global shift can fix a bimodal offset.
        #
        # So the carrier now matches the corpus register: a long weather
        # declarative, target word MID-sentence and well clear of the final
        # fall. Frames rotate so one prosodic contour does not dominate.
        import hashlib
        FRAMES = [
            "Areas of {} will develop across the region later this "
            "afternoon and into the evening hours.",
            "The forecast calls for {} with winds becoming light and "
            "variable again overnight near the coast.",
            "Expect {} inland through the afternoon as temperatures fall "
            "slowly toward the middle sixties.",
            "Periods of {} are likely near the shoreline before the front "
            "moves east of the mountains tonight.",
        ]
        made = []
        for i in range(0, len(pool), a.per_sentence):
            grp = pool[i:i + a.per_sentence]
            ws = ", ".join(w for w, _p in grp)
            text = FRAMES[i % len(FRAMES)].format(ws)
            h = hashlib.sha1(text.encode("utf-8")).hexdigest()[:10]
            made.append((f"gap_{h}", text))
        print(f"  {len(pool):,} target items -> {len(made):,} carriers "
              f"in weather register")

        tdir, fedir = SCRATCH / "ctexts", SCRATCH / "cfe"
        capture_fe([{"id": i, "text": t} for i, t in made], tdir, fedir,
                   a.workers)
        ctext = dict(made)
        cov = {}
        for sid, _t in made:
            fp = fedir / f"{sid}.fe"
            if fp.is_file():
                try:
                    cov[sid] = fe_pairs(fp)
                except (OSError, ValueError):
                    pass
        # ⚠ VERIFIED, not intended. A carrier only counts for the pairs the FE
        # actually produced in it.
        added = 0
        while need:
            best, gain = None, 0
            for sid, ps in cov.items():
                g = len(ps & need)
                if g > gain:
                    best, gain = sid, g
            if best is None or gain < 1:
                break
            chosen.append((best, gain, sorted(cov[best] & need)))
            text_of[best] = ctext[best]
            need -= cov[best]
            del cov[best]
            added += 1
        covered = len(want) - len(need)
        print(f"  carriers kept: {added:,}; coverage now "
              f"{covered:,}/{len(want):,} ({100.0*covered/len(want):.1f}%)")
        if need:
            print(f"  still uncovered: {len(need):,}")
            for p in sorted(need, key=lambda q: -jcount.get(q, 0))[:15]:
                print(f"    {p[0]:>3s} -> {p[1]:<3s}  (jill {jcount[p]:,})")

    plan = {
        "targets": [list(p) for p in want],
        "uncovered": [list(p) for p in sorted(need)],
        "phrases": [{"id": sid, "text": text_of[sid], "new_pairs": gain,
                     "pairs": [list(p) for p in ps]}
                    for sid, gain, ps in chosen],
    }
    pj = SCRATCH / "rvcplan.json"
    pj.write_text(json.dumps(plan, indent=1), encoding="utf-8")
    print(f"\nplan -> {pj}")

    if not a.emit:
        return _plan_only()
    return emit(a, chosen, text_of)


def _plan_only():
    print("re-run with --emit to render and segment the chosen phrases")
    return 0


def emit(a, chosen, text_of):
    """Render the chosen phrases through jill and capture ENGINE segmentation.

    ⭐ This is the whole reason the material is sourced from a vendor voice
    rendered by our own engine: `SPFY_UID_DUMP` gives the phone the FE asked
    for and the boundary the engine placed, exact by construction. Do NOT
    re-align these with MFA -- for renders of our own engine that chain
    measured 100% word error against 12.5% for the engine path.
    """
    root = Path(a.out) if a.out else (CLONE_ROOT / "en-US" / GAP_VOICE /
                                      "output")
    wdir = root / "decoded_vdb"        # rvc_batch.py's default input
    sdir = root / "seg"
    wdir.mkdir(parents=True, exist_ok=True)
    sdir.mkdir(parents=True, exist_ok=True)
    d = L.VOICES["jill"]
    print(f"\nrendering {len(chosen):,} phrases with vendor jill -> {wdir}")

    def render(item):
        sid, _g, _ps = item
        out = wdir / f"{sid}.wav"
        if out.is_file():
            return sid, True
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("SPFY_")}
        p = subprocess.run(
            [str(L.SYNTH), str(d / "jill.vin"), str(d / "jill8.vdb"),
             str(d / "jill.vcf"), text_of[sid], str(out)],
            capture_output=True, text=True, env=env, timeout=300)
        return sid, p.returncode == 0 and out.is_file()

    ok = 0
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        for sid, good in ex.map(render, chosen):
            ok += good
    print(f"  rendered {ok:,}/{len(chosen):,}")

    # ⭐ Engine segmentation, the whole reason to source these from jill.
    feat, n_units = SC.source_units("jill")
    jobs = [(sid, text_of[sid], wdir, sdir, feat, n_units)
            for sid, _g, _p in chosen if (wdir / f"{sid}.wav").is_file()]
    print(f"capturing engine segmentation for {len(jobs):,} renders")
    n_seg = n_det = 0
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        for stem, n_slots, det, _fem in ex.map(SC.capture, jobs):
            n_seg += n_slots > 0
            n_det += bool(det)
    print(f"  {n_seg:,} segmented, {n_det:,} byte-identical on re-render "
          f"(determinism control)")

    man = root / "manifest.csv"
    with open(man, "w", encoding="utf-8", newline="") as f:
        f.write("id,seconds,new_pairs,pairs,text\n")
        for sid, gain, ps in chosen:
            w = wdir / f"{sid}.wav"
            if not w.is_file():
                continue
            with wave.open(str(w)) as ww:
                secs = ww.getnframes() / float(ww.getframerate())
            pairs = " ".join(f"{x}>{y}" for x, y in ps)
            txt = text_of[sid].replace('"', "'").replace("\n", " ")
            f.write(f'{sid},{secs:.4f},{gain},"{pairs}","{txt}"\n')
    print(f"manifest -> {man}")

    readme = root / "README_GAPFILL.md"
    readme.write_text(f"""# Jill -> Donna gap fill

{len(chosen)} phrases rendered by **vendor jill**, selected either for the
ordered phone pairs Donna's inventory cannot join, or (with `--phrases`) for
the phones her corpus does not contain at all.

    decoded_vdb/*.wav   8 kHz mono, what rvc_batch.py reads
    seg/*.seg           ENGINE half-phone segmentation of the SAME renders
    manifest.csv        id, seconds, pairs covered, text

## Convert

    cd {CLONE_ROOT}
    venv\\Scripts\\python.exe rvc_batch.py {GAP_VOICE} --model <donna_model>

Reads `decoded_vdb/`, writes `output/{GAP_VOICE}_rvc/`. Do NOT run
merge_vdb_wavs.py -- there is no VDB to merge into; these become NEW units.

## What matters on the way back

* `seg/<id>.seg` describes the JILL render. Conversion was measured
  time-preserving to within one 5 ms frame with no progressive drift, but each
  file's duration is in `manifest.csv` -- compare it against the converted
  duration and rescale the seg by the ratio rather than assuming.
* Converted output is 32 kHz; the VDB is 8 kHz u-law, so downsample.
* These units are RVC-derived. Tag provenance per unit, prefer her real audio
  wherever it exists, and never cite them as evidence for anything about the
  original engine or voice.
""", encoding="utf-8")
    print(f"readme   -> {readme}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
