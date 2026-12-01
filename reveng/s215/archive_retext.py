"""Phrase breaks put back into archive transcripts.
The text CRS fed to 2.1.5 came from the NWS product through the formatter (NWRWAVES PostProcess): "..." became a
comma, "." stayed, bullets and line breaks became nothing. The recogniser's transcript loses about a quarter of
those commas, so the front end reads "warning for northeastern" as one phrase where 2.1.5 spoke "warning for," +
break. 2.1.5 is deterministic: a break is audible as silence (comma about 240 ms, period about 480 ms by the forced
aligner), and a real one is QUIET in the recording (an aligner gap of 140-180 ms alone is mostly not).
A boundary = between two transcript words whose front-end words sit next to each other in the aligner's TextGrid.
  calib  CLIPS_DIR FA_DIR FE_DIR    answer key = the IEM product of the files crs-iem matched: aligner silence and quiet
                                    stretch of the recording per kind of boundary; unmarked pairs that are always silent
  score  CLIPS_DIR FA_DIR FE_DIR    the audio-only rule on the matched files, counted against the product
  write  CLIPS_DIR FA_DIR FE_DIR OUT_DIR [--no-product] [--fix-words]
                                    --fix-words: in matched files, a transcript word that is a mishearing of the
                                    product's word at that place ("tornado wash" / WATCH) takes the product's spelling
                                    OUT_DIR/<stem>.txt with the breaks restored (wav and words.json linked): a product
                                    break is a break; elsewhere an unmarked boundary the front end runs through gets a
                                    comma when the aligner gap is --comma ms (140) and --quiet ms (100) of it are quiet;
                                    a transcript comma with no gap and no quiet goes
  check  CLIPS_DIR FA_DIR FE_DIR    the front end's pauses against the recording's quiet gaps (before / after measure)
  grids  OLD_FE OLD_FA NEW_FE NEW_CLIPS NEW_FA    word times for the restored text (kept where the words are the same)
  MTCUF_WAYBACK is set here to FA_DIR (wb_tile reads the TextGrids from it)."""
import difflib
import json
import os
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import soundfile as sf

DB = "/home/wags/Documents/crs-iem/data/crs_iem.db"
TOK = re.compile(r"[A-Za-z0-9']+|\.\.\.+|[.,;:!?*]|\n[ \t]*\n|\n")
AMPM = re.compile(r"(?i)([ap])\.?m\.?([,;:]?)")
WORD_FIX = {}
NEVER = set("north south east west northern southern eastern western northeast northwest southeast southwest northeastern northwestern "
            "southeastern southwestern monday tuesday wednesday thursday friday saturday sunday morning evening warning watch "
            "standard daylight central mountain pacific tonight today".split()) - {"watch"}


def arg(name, default):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


T_C, T_P, Q_C = float(arg("--comma", 140)), float(arg("--period", 360)), float(arg("--quiet", 100))


def norm(w):
    return re.sub(r"[^a-z0-9]", "", w.lower())


def product_tokens(text):
    """[(word, class of what follows it)]: E "..." P ".!?" C ",;:" B bullet / blank line N line break - nothing"""
    m = re.search(r"\n[^\n]*\b(19|20)\d\d[ \t]*\n", text)
    body = text[m.end():] if m else text
    for mark in ("&&", "LAT...LON"):
        c = body.find(mark)
        if c >= 0:
            body = body[:c]
    out = []
    for t in TOK.findall(body):
        if re.match(r"[A-Za-z0-9']", t):
            out.append([t, set()])
        elif out:
            out[-1][1].add("E" if t.startswith("..") else "P" if t in ".!?" else "C" if t in ",;:" else "B" if t == "*" or t.count("\n") > 1 else "N")
    return [(w, next((c for c in "EPCBN" if c in s), "-")) for w, s in out]


def split(w):
    """transcript word -> (the word without its mark, mark class - / C / P)"""
    m = AMPM.fullmatch(w)
    if m:
        return f"{m[1].lower()}.m.", "C" if m[2] else "-"
    core = re.sub(r"[.,;:!?]+$", "", w)
    tail = w[len(core):]
    return core, "P" if re.search(r"[.!?]", tail) else "C" if tail else "-"


def products():
    db = sqlite3.connect(f"file:{arg('--db', DB)}?mode=ro&immutable=1", uri=True)
    q = "select m.path, p.text from matches m join products p using(product_id) where m.method like 'accepted%'"
    return {path.split("synced\\", 1)[-1].replace("\\", "/"): text for path, text in db.execute(q)}


def bounds(stem, fe_dir, words, W, WD):
    """{k: (end of transcript word k, start of word k+1, the front end pauses there)} by the forced aligner; a word
    the front end writes as several ("4.30" -> four thirty) counts by its first / last front-end word"""
    try:
        fw, _ = WD.fe_words(fe_dir / f"{stem}.fe")
        grid, _ = W.tg_tiers(stem)
    except OSError:
        return {}
    g = difflib.SequenceMatcher(None, [w for w, _, _, _ in fw], ["".join(W.WORD.findall(w)) for w, _, _ in grid], autojunk=False)
    f2g = {b.a + o: b.b + o for b in g.get_matching_blocks() for o in range(b.size)}
    ops = difflib.SequenceMatcher(None, [norm(w) for w, _, _ in words], [w for w, _, _, _ in fw], autojunk=False).get_opcodes()
    k2i = {}
    for n, (tag, a1, a2, b1, b2) in enumerate(ops):
        if tag == "equal":
            k2i.update({a1 + o: b1 + o for o in range(a2 - a1 - 1)})
        if a2 > a1 and b2 > b1 and n + 1 < len(ops) and ops[n + 1][2] > ops[n + 1][1] and ops[n + 1][4] > ops[n + 1][3]:
            k2i[a2 - 1] = b2 - 1
    out = {}
    for k, i in k2i.items():
        if i in f2g and f2g.get(i + 1) == f2g[i] + 1:
            out[k] = (grid[f2g[i]][2], grid[f2g[i + 1]][1], fw[i + 1][2])
    return out


def clip_db(path):
    """frame levels (10 ms) of a clip, its noise floor and its speech level"""
    x, sr = sf.read(path, dtype="float32")
    x = x if x.ndim == 1 else x.mean(axis=1)
    hop = sr // 100
    n = len(x) // hop
    e = np.convolve((x[:n * hop].reshape(n, hop) ** 2).mean(axis=1), np.ones(2) / 2, mode="same")
    db = 10 * np.log10(e + 1e-10)
    return db, np.percentile(db, 5), np.percentile(db, 90)


def quiet_run(lv, a, b):
    """longest stretch (ms) nearer the clip's noise floor than its speech level, from 60 ms before the end of one
    word to 60 ms after the start of the next"""
    db, floor, top = lv
    best = cur = 0
    for v in db[max(0, int(a * 100) - 6):min(len(db), int(b * 100) + 7)] < floor + 0.35 * (top - floor):
        cur = cur + 1 if v else 0
        best = max(best, cur)
    return 10 * best


def decide(have, c, gap, quiet, fe_pause):
    """the mark after a word: have = the transcript's, c = the product's class there (None: no product / not shared)"""
    if c in ("E", "C", "P"):
        if (c == "P" and have == "P") or gap is None:
            return "P" if c == "P" else "C"
        return "P" if gap >= T_P else "C"
    if gap is None:
        return have
    if have == "-":
        if not fe_pause and gap >= T_C and quiet >= Q_C:
            return "P" if gap >= T_P + 40 and quiet >= 250 else "C"
        return "-"
    if have == "C" and gap < 100 and quiet < 60:
        return "-"
    return have


def product_marks(pt, clips):
    """per clip stem {k: product class after transcript word k} at boundaries the product and the transcript share"""
    pw = [norm(w) for w, _ in pt]
    aw, meta = [], []
    for _, stem, words in sorted(clips):
        for k, (w, _, _) in enumerate(words):
            aw.append(norm(w))
            meta.append((stem, k))
    out = defaultdict(dict)
    ops = difflib.SequenceMatcher(None, pw, aw, autojunk=False).get_opcodes()
    for n, (tag, i1, i2, j1, j2) in enumerate(ops):
        if tag == "equal":
            for o in range(i2 - i1 - 1):
                i, j = i1 + o, j1 + o
                if meta[j][0] == meta[j + 1][0]:
                    out[meta[j][0]][meta[j][1]] = pt[i][1]
        elif (tag == "replace" and i2 - i1 == j2 - j1 <= 3 and 0 < n < len(ops) - 1 and ops[n - 1][0] == ops[n + 1][0] == "equal"
              and ops[n - 1][2] - ops[n - 1][1] >= 2 and ops[n + 1][2] - ops[n + 1][1] >= 2):
            for i, j in zip(range(i1, i2), range(j1, j2)):
                if misheard(pw[i], aw[j]):
                    WORD_FIX[meta[j]] = pt[i][0]
    return out


def misheard(p, a):
    """is transcript word a a mishearing of product word p (both between words the two texts agree on)? Alike in
    spelling, not a number, not an inflection of each other, not one of the words that differ by meaning"""
    if len(p) < 4 or len(a) < 4 or not p.isalpha() or not a.isalpha() or p.startswith(a) or a.startswith(p) or p in NEVER or a in NEVER:
        return False
    return difflib.SequenceMatcher(None, p, a, autojunk=False).ratio() >= 0.6


def load(clips_dir):
    out = {}
    for f in sorted(clips_dir.glob("*.words.json")):
        j = json.loads(f.read_text())
        out[f.name[:-len(".words.json")]] = (j["source"], j["start_s"], j["words"])
    return out


def matched(clips):
    prod = products()
    by_src = defaultdict(list)
    for stem, (src, t0, words) in clips.items():
        if src in prod:
            by_src[src].append((t0, stem, words))
    marks = {}
    for src, cl in by_src.items():
        marks.update(product_marks(product_tokens(prod[src]), cl))
    return marks, len(by_src)


def records(clips_dir, fe_dir, W, WD):
    """(product class, transcript mark, aligner gap ms, quiet ms, front end pauses, word, next word) per shared boundary"""
    clips = load(clips_dir)
    marks, n_files = matched(clips)
    rec = []
    for stem, pm in marks.items():
        words = clips[stem][2]
        bd = bounds(stem, fe_dir, words, W, WD)
        try:
            lv = clip_db(clips_dir / f"{stem}.wav")
        except (OSError, RuntimeError):
            continue
        for k, c in pm.items():
            if k in bd:
                a, b, fp = bd[k]
                rec.append((c, split(words[k][0])[1], 1000 * (b - a), quiet_run(lv, a, b), fp, norm(words[k][0]), norm(words[k + 1][0])))
    print(f"{clips_dir.name}: {n_files} matched files, {len(rec)} shared word boundaries with aligner times")
    return rec


def calib(clips_dir, fe_dir, W, WD):
    rec = records(clips_dir, fe_dir, W, WD)
    cls, wrote = np.array([r[0] for r in rec]), np.array([r[1] for r in rec])
    g, q, fep = np.array([r[2] for r in rec]), np.array([r[3] for r in rec]), np.array([r[4] for r in rec])
    brk, non = np.isin(cls, ["E", "C"]), np.isin(cls, ["B", "N", "-"])
    print("   kind of boundary                                    n   front end pauses   aligner gap ms p10/p50/p90   quiet ms p10/p50/p90   quiet 100+")
    for name, sel in (("product comma, transcript kept it", brk & (wrote != "-")), ("product comma, transcript lost it", brk & (wrote == "-")),
                      ("product period", cls == "P"), ("unmarked, gap 240+", non & (wrote == "-") & (g >= 240)),
                      ("unmarked, gap 180-240", non & (wrote == "-") & (g >= 180) & (g < 240)), ("unmarked, gap 140-180", non & (wrote == "-") & (g >= 140) & (g < 180)),
                      ("unmarked, gap under 140", non & (wrote == "-") & (g < 140)), ("transcript comma only", non & (wrote == "C"))):
        if sel.sum():
            print(f"   {name:42s} {sel.sum():7d}   {100 * fep[sel].mean():5.1f}%            {np.percentile(g[sel], [10, 50, 90]).round()}       "
                  f"{np.percentile(q[sel], [10, 50, 90]).round()}      {100 * (q[sel] >= 100).mean():5.1f}%")
    both = np.isin(cls, ["E", "P"])
    print("   comma or period by the aligner gap: " + ", ".join(f"{t} ms {100 * ((g[both] >= t) == (cls[both] == 'P')).mean():.1f}%" for t in (320, 360, 400)))
    pairs, paused = Counter(), Counter()
    for r in rec:
        if r[0] in "BN-" and r[1] == "-":
            pairs[(r[5], r[6])] += 1
            paused[(r[5], r[6])] += r[2] >= T_C and r[3] >= Q_C
    top = sorted((k for k in pairs if pairs[k] >= 12), key=lambda k: -paused[k] / pairs[k])[:40]
    print("   unmarked word pairs most often silent AND quiet (pair, times seen, share): " + "; ".join(f"{a} {b} {pairs[(a, b)]} {100 * paused[(a, b)] / pairs[(a, b)]:.0f}%" for a, b in top))


def score(clips_dir, fe_dir, W, WD):
    rec = records(clips_dir, fe_dir, W, WD)
    n = Counter()
    for c, have, gap, quiet, fp, _, _ in rec:
        truth = c in "ECP"
        got = decide(have, None, gap, quiet, fp)
        key = ("break" if truth else "none", have)
        n[key] += 1
        n[key + (got,)] += 1
        n[key + ("fe",)] += fp
    print(f"   audio-only rule (gap {T_C:.0f} ms, quiet {Q_C:.0f} ms) against the product:")
    for key, label in ((("break", "-"), "product break, transcript lost it"), (("break", "C"), "product break, transcript comma"), (("break", "P"), "product break, transcript period"),
                       (("none", "-"), "product none, transcript none"), (("none", "C"), "product none, transcript comma"), (("none", "P"), "product none, transcript period")):
        t = max(n[key], 1)
        print(f"      {label:36s} {n[key]:7d} (front end already pauses at {100 * n[key + ('fe',)] / t:5.1f}%)  ->  none {n[key + ('-',)]:6d}   comma {n[key + ('C',)]:6d}   period {n[key + ('P',)]:6d}")
    lost, fresh = n[("break", "-")], n[("none", "-")]
    hit = n[("break", "-", "C")] + n[("break", "-", "P")]
    new = n[("none", "-", "C")] + n[("none", "-", "P")]
    print(f"   lost breaks put back: {hit} of {lost} ({100 * hit / max(lost, 1):.1f}%; the front end has another {n[('break', '-', 'fe')]} by itself); "
          f"marks added where the product has none: {new} of {fresh} ({100 * new / max(fresh, 1):.2f}%)")


def write(clips_dir, fe_dir, out, W, WD):
    out.mkdir(parents=True, exist_ok=True)
    clips = load(clips_dir)
    marks, n_files = matched(clips) if "--no-product" not in sys.argv else ({}, 0)
    n, fixes = Counter(), Counter()
    for stem, (src, t0, words) in clips.items():
        bd = bounds(stem, fe_dir, words, W, WD)
        pm = marks.get(stem, {})
        try:
            lv = clip_db(clips_dir / f"{stem}.wav")
        except (OSError, RuntimeError):
            lv, bd = None, {}
        toks = []
        for k, (w, _, _) in enumerate(words):
            core, have = split(w)
            fix = WORD_FIX.get((stem, k)) if "--fix-words" in sys.argv else None
            if fix:
                fixes[(norm(core), fix.lower())] += 1
                w = w.replace(core, fix.capitalize() if core[:1].isupper() else fix.lower(), 1)
                core, have = split(w)
            want = have
            if k + 1 < len(words):
                c = pm.get(k)
                if k in bd:
                    a, b, fp = bd[k]
                    want = decide(have, c, 1000 * (b - a), quiet_run(lv, a, b), fp)
                else:
                    want = decide(have, c, None, None, False)
                n["boundaries"] += 1
                n["timed"] += k in bd
                n["from the product"] += c in ("E", "C", "P")
                n[f"{have}>{want}"] += have != want
            tail = w[len(core):] if want == have and not AMPM.fullmatch(w) else {"C": ",", "P": ".", "-": ""}[want]
            toks.append(core + ("" if AMPM.fullmatch(w) and want == "P" else tail))
        (out / f"{stem}.txt").write_text(" ".join(toks) + "\n", encoding="utf-8")
        for ext in ("wav", "words.json"):
            dst = out / f"{stem}.{ext}"
            if not dst.exists() and (clips_dir / f"{stem}.{ext}").exists():
                os.symlink((clips_dir / f"{stem}.{ext}").resolve(), dst)
    b = max(n["boundaries"], 1)
    print(f"{len(clips)} clips -> {out}; {n['boundaries']} word boundaries, {100 * n['timed'] / b:.1f}% with aligner times, {n_files} files with a matched product "
          f"({100 * n['from the product'] / b:.1f}% of boundaries are product breaks)")
    print("   changes (transcript mark > restored mark; - none, C comma, P period): " + ", ".join(f"{k} {v} ({100 * v / b:.2f}%)" for k, v in sorted(n.items()) if ">" in k and v))
    if fixes:
        print(f"   misheard words set to the product's: {sum(fixes.values())} ({len(fixes)} different); most frequent (heard > product): "
              + "; ".join(f"{a} > {p} ×{c}" for (a, p), c in fixes.most_common(60)))


def check(clips_dir, fe_dir, W, WD):
    """the front end's pauses against the recording's quiet gaps, over every clip"""
    n = np.zeros((2, 2), np.int64)
    clips = 0
    for f in sorted(fe_dir.glob("*.fe")):
        try:
            fw, _ = WD.fe_words(f)
            grid, _ = W.tg_tiers(f.stem)
            lv = clip_db(clips_dir / f"{f.stem}.wav")
        except (OSError, RuntimeError):
            continue
        clips += 1
        g = difflib.SequenceMatcher(None, [w for w, _, _, _ in fw], ["".join(W.WORD.findall(w)) for w, _, _ in grid], autojunk=False)
        for b in g.get_matching_blocks():
            for o in range(b.size - 1):
                i, j = b.a + o, b.b + o
                a, e = grid[j][2], grid[j + 1][1]
                n[int(fw[i + 1][2]), int(1000 * (e - a) >= T_C and quiet_run(lv, a, e) >= Q_C)] += 1
    t = n.sum()
    print(f"{fe_dir.name}: {clips} clips, {t} word boundaries")
    print(f"   front end pauses, recording has a break:   {n[1, 1]:6d} ({100 * n[1, 1] / t:.2f}%)")
    print(f"   front end pauses, recording has none:      {n[1, 0]:6d} ({100 * n[1, 0] / t:.2f}%)   <- breaks the text has too many")
    print(f"   front end runs on, recording has a break:  {n[0, 1]:6d} ({100 * n[0, 1] / t:.2f}%)   <- breaks the text is missing")
    print(f"   of the recording's breaks, the front end has {100 * n[1, 1] / max(n[:, 1].sum(), 1):.1f}%; of the front end's pauses, the recording has {100 * n[1, 1] / max(n[1].sum(), 1):.1f}%")


def grids(old_fe, old_fa, new_fe, new_clips, new_fa, WD):
    """word times for the restored text: the aligner only sees the words, so a clip whose front-end words are the
    same as before keeps its TextGrid; the others are aligned again"""
    import fa_align as FA
    new_fa.mkdir(parents=True, exist_ok=True)
    same = redo = 0
    for f in sorted(new_fe.glob("*.fe")):
        stem = f.stem
        dst = new_fa / f"{stem}.TextGrid"
        for ext in (".wav", ".txt", ".words.json"):
            src = new_clips / f"{stem}{ext}"
            if src.exists() and not (new_fa / src.name).exists():
                (new_fa / src.name).symlink_to(src)
        if dst.exists():
            continue
        old = old_fa / f"{stem}.TextGrid"
        if old.exists() and (old_fe / f.name).exists() and [w[0] for w in WD.fe_words(f)[0]] == [w[0] for w in WD.fe_words(old_fe / f.name)[0]]:
            dst.write_bytes(old.read_bytes())
            same += 1
            continue
        try:
            iv = FA.align(new_clips / f"{stem}.wav", FA.fe_words(f))
        except Exception as e:  # noqa: BLE001
            print(f"skip {stem}: {type(e).__name__} {e}")
            continue
        FA.write_grid(dst, iv, sf.info(str(new_clips / f"{stem}.wav")).duration)
        redo += 1
    print(f"{same} TextGrids kept (same words), {redo} aligned again -> {new_fa}")


def main():
    mode = sys.argv[1]
    sys.path.insert(0, "/home/wags/Documents/mtcuf/tools")
    if mode == "grids":
        import wb_dense as WD
        grids(Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]), Path(sys.argv[5]), Path(sys.argv[6]), WD)
        return
    clips_dir, fa_dir, fe_dir = Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4])
    os.environ["MTCUF_WAYBACK"] = str(fa_dir)
    import wb_dense as WD
    import wb_tile as W
    if mode == "calib":
        calib(clips_dir, fe_dir, W, WD)
    elif mode == "score":
        score(clips_dir, fe_dir, W, WD)
    elif mode == "check":
        check(clips_dir, fe_dir, W, WD)
    else:
        write(clips_dir, fe_dir, Path(sys.argv[5]), W, WD)


if __name__ == "__main__":
    main()
