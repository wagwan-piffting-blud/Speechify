#!/usr/bin/env python3
r"""GATE: does the TextGrid say each word at the time the AUDIO says it?

⛔⛔ THE FAILURE THIS EXISTS TO CATCH IS SILENT AND EVERY OTHER CHECK PASSES.

CRS Tom, 2026-08-29. The corpus text was RIGHT, the dictionary was RIGHT, the
FE was RIGHT, and the voice still said "fridayty" for the number 20:

    ind_20130420130216_INDSAFNW2      289 words, ~110 s
      TextGrid says   "twenty" at 95.00 s   "friday" at 100.85 s
      audio 93.5-97.5 s actually says   "Thursday night and Friday, partly cloudy"

MFA's grid had slipped several seconds against the audio, so units cut at the
grid's "twenty" carry the acoustics of "Friday". Every existing check passes:

    spfy_vb_verify --expect-clean     47 passed
    vb_alignaudit (FE vs TextGrid)    clean -- both sides derive from the grid
    vb_texttruth (text vs ASR)        this recording scored <= 0.15

⭐ WHY vb_texttruth CANNOT SEE IT. That gate asks **what** was said; this is a
**when** problem. One slipped span in 289 words barely moves whole-recording
WER, and on this corpus its ranking is dominated by number density anyway --
the `.lab` is FE-spelled ("fiftys", "pea em") while Whisper writes digits, so
correctly labelled number-heavy recordings score 0.4+ while the broken one
scores 0.15. Dropping on that score deletes the recordings that teach the voice
to say numbers and keeps the one that is actually wrong.

⭐ WHAT MAKES THE ASR ADMISSIBLE. Whisper heard the AUDIO and had no part in
producing the grid, so its word timestamps are an independent witness to WHEN.
This is ASR as a DISCRIMINATOR, never as engine input ([[feedback_crs_text_layers]]).

⭐⭐⭐ THE THREE ARMS, AND WHY THEY PRINT IN THIS ORDER. A gate that cannot
fail is not a gate, and a ceiling read after the result is not a ceiling. All
three go through ONE code path; only the input differs:

  FLOOR   synthetic renders (5 s, clean text, trivially alignable) -- what a
          TRUE match scores through this exact pipeline. This is the ASR
          timestamp noise, not zero.
  SHIFT   the recordings under test with every grid time moved +2.0 s. Must
          come back at ~2.0 s or the instrument is blind and nothing it says
          about the real arm means anything.
  REAL    the recordings under test.

FLOOR and SHIFT print BEFORE REAL, deliberately.

    py vb_aligndrift.py --audio /home/wags/ctmp/px2elM_tom --tg /home/wags/ctmp/px2elM_tom_tg \
                        --cache /home/wags/ctmp/aligndrift_tom
    py vb_aligndrift.py --audio ... --tg ... --cache ... \
                        --drop-over 0.30 --out /home/wags/ctmp/drifted.txt

⚠ Run it with the faster-whisper interpreter, which is NOT the general venv:
    /home/wags/.venvs/speechify/bin/python
The ASR pass runs automatically for any stem missing from --cache and is
resumable; --no-asr scores what is cached and refuses to invent the rest.

⚠ ONE recording per transcribe() call. Batched ASR moves text between files
([[feedback_asr_batching_leaks_between_files]]). --asr-workers is a VRAM
budget, not a core count ([[feedback_gpu_workers_tdr]]); CPU-side scoring gets
the 24 threads.

Exit 0 if the corpus passes, 1 if it does not, 2 if it could not be judged.

SPDX-License-Identifier: GPL-3.0-or-later
"""
import argparse
import json
import os
import random
import re
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from vb_stemclass import stem_is_synth              # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

MIN_MATCH = 8               # matched word pairs below which a row is UNSCORED
MIN_RATE = 0.35             # matched / min(len) below which a row is UNSCORED
TOL = 0.50                  # seconds; a matched word further off than this is
                            # counted in frac_bad

# ⭐ THE HEADLINE STATISTIC IS p90, NOT THE MEDIAN. A grid that slips partway
# through a recording leaves the median at zero -- the self-test's 5 s slip
# scores median 0.000 -- while every unit cut after the slip is mislabelled.
# Half a recording of wrong units is not half a defect.

# ---------------------------------------------------------------- tokenising

_ONES = ("zero one two three four five six seven eight nine ten eleven twelve "
         "thirteen fourteen fifteen sixteen seventeen eighteen nineteen").split()
_TENS = ("", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy",
         "eighty", "ninety")
_ORD = {"one": "first", "two": "second", "three": "third", "five": "fifth",
        "eight": "eighth", "nine": "ninth", "twelve": "twelfth"}

# The FE spells decade plurals without the -ies: "in the upper fiftys".
_DECADE = {"twenties": "twentys", "thirties": "thirtys", "forties": "fortys",
           "fourties": "fortys", "fourty": "forty", "fifties": "fiftys",
           "sixties": "sixtys", "seventies": "seventys", "eighties": "eightys",
           "nineties": "ninetys"}

_ABBREV = {"pm": ["pea", "em"], "am": ["ay", "em"], "mph": ["miles", "an", "hour"],
           "st": ["saint"], "mt": ["mount"], "ft": ["feet"], "hwy": ["highway"],
           "us": ["u", "s"], "n": ["north"], "s": ["south"], "e": ["east"],
           "w": ["west"], "nw": ["northwest"], "ne": ["northeast"],
           "sw": ["southwest"], "se": ["southeast"]}


def _spell(n):
    """American integer words, no 'and'. 0 <= n < 1_000_000."""
    if n < 20:
        return [_ONES[n]]
    if n < 100:
        t = [_TENS[n // 10]]
        return t if n % 10 == 0 else t + [_ONES[n % 10]]
    if n < 1000:
        h = [_ONES[n // 100], "hundred"]
        return h if n % 100 == 0 else h + _spell(n % 100)
    if n < 1_000_000:
        k = _spell(n // 1000) + ["thousand"]
        return k if n % 1000 == 0 else k + _spell(n % 1000)
    return [str(n)]


def _spell_year(n):
    """1995 -> nineteen ninety five; 2005 -> two thousand five."""
    if 1100 <= n < 2000 and n % 100 != 0:
        lo = n % 100
        return _spell(n // 100) + (["oh"] + _spell(lo) if lo < 10
                                   else _spell(lo))
    return _spell(n)


def _expand(tok):
    """One raw token -> the words the FE would have written for it."""
    if tok in _DECADE:
        return [_DECADE[tok]]
    if tok.isalpha():
        return _ABBREV.get(tok, [tok]) if len(tok) <= 3 else [tok]

    m = re.fullmatch(r"(\d+)s", tok)                 # 50s -> fiftys
    if m:
        w = _spell(int(m.group(1)))
        return w[:-1] + [w[-1] + "s"]
    m = re.fullmatch(r"(\d+)(?:st|nd|rd|th)", tok)   # 21st -> twenty first
    if m:
        w = _spell(int(m.group(1)))
        last = w[-1]
        if last in _ORD:
            last = _ORD[last]
        elif last.endswith("y"):
            last = last[:-1] + "ieth"
        else:
            last = last + "th"
        return w[:-1] + [last]
    m = re.fullmatch(r"(\d+):(\d+)", tok)            # 5:30 -> five thirty
    if m:
        h, mi = int(m.group(1)), int(m.group(2))
        return _spell(h) + (["oclock"] if mi == 0 else
                            (["oh"] + _spell(mi) if mi < 10 else _spell(mi)))
    m = re.fullmatch(r"(\d+)\.(\d+)", tok)           # 1.5 -> one point five
    if m:
        return (_spell(int(m.group(1))) + ["point"]
                + [_ONES[int(d)] for d in m.group(2)])
    if tok.isdigit():
        n = int(tok)
        return _spell_year(n) if len(tok) == 4 else _spell(n)

    out = []
    for part in re.findall(r"\d+|[a-z]+", tok):
        out.extend(_expand(part))
    return out or [tok]


def norm_tokens(s):
    """Comparable word stream from either an ASR hypothesis or a lab."""
    s = (s or "").lower().replace("\u2019", "'").replace("%", " percent ")
    s = s.replace("\u00b0", " degrees ")
    out = []
    for raw in re.findall(r"[a-z0-9]+(?:[.:][a-z0-9]+)*", s):
        out.extend(_expand(raw.strip(".")))
    return [w for w in out if w]


def _lev1(a, b):
    """True when a and b are within one edit. Cheap, bails on length."""
    la, lb = len(a), len(b)
    if abs(la - lb) > 1:
        return False
    if la > lb:
        a, b, la, lb = b, a, lb, la
    i = j = 0
    slack = True
    while i < la and j < lb:
        if a[i] == b[j]:
            i += 1
            j += 1
            continue
        if not slack:
            return False
        slack = False
        if la == lb:
            i += 1
        j += 1
    return True


def _fuzzy(a, b):
    return a == b or (len(a) >= 5 and len(b) >= 5 and _lev1(a, b))


# ---------------------------------------------------------------- alignment

def align(a, b):
    """Monotonic global alignment. Returns matched (i, j) index pairs.

    Content-based and order-preserving, so when the two word sequences agree
    -- which is the case this tool is for, a RIGHT transcript on a WRONG
    timeline -- the pairing is essentially the identity and every reported
    delta is a genuine timing error rather than a mispairing.
    """
    n, m = len(a), len(b)
    if not n or not m:
        return []
    prev = np.arange(0, -(m + 1), -1, dtype=np.int32)
    ptr = np.zeros((n + 1, m + 1), dtype=np.int8)     # 1 diag, 2 up, 3 left
    ptr[0, 1:] = 3
    ptr[1:, 0] = 2
    for i in range(1, n + 1):
        ai = a[i - 1]
        cur = np.empty(m + 1, dtype=np.int32)
        cur[0] = -i
        row = ptr[i]
        best_prev = prev
        for j in range(1, m + 1):
            bj = b[j - 1]
            if ai == bj:
                sc = 2
            elif _fuzzy(ai, bj):
                sc = 1
            else:
                sc = -1
            d = best_prev[j - 1] + sc
            u = best_prev[j] - 1
            l = cur[j - 1] - 1
            if d >= u and d >= l:
                cur[j] = d
                row[j] = 1 if sc > 0 else 0
            elif u >= l:
                cur[j] = u
                row[j] = 2
            else:
                cur[j] = l
                row[j] = 3
        prev = cur

    out = []
    i, j = n, m
    while i > 0 and j > 0:
        p = ptr[i, j]
        if p in (0, 1):
            if p == 1:
                out.append((i - 1, j - 1))
            i -= 1
            j -= 1
        elif p == 2:
            i -= 1
        else:
            j -= 1
    out.reverse()
    return out


# ---------------------------------------------------------------- TextGrid

_TG_ITEM = re.compile(
    r'intervals\s*\[\d+\]:\s*'
    r'xmin\s*=\s*([-\d.eE+]+)\s*'
    r'xmax\s*=\s*([-\d.eE+]+)\s*'
    r'text\s*=\s*"([^"]*)"', re.S)

_SILENCE = {"", "sil", "sp", "spn", "<eps>"}


def tg_words(path):
    """(word, start, end) from the first IntervalTier named "words"."""
    t = path.read_text(encoding="utf-8", errors="replace")
    i = t.find('name = "words"')
    if i < 0:
        return None
    j = t.find('name = "phones"', i)
    seg = t[i:j] if j > i else t[i:]
    out = []
    for m in _TG_ITEM.finditer(seg):
        w = m.group(3).strip().lower()
        if w in _SILENCE:
            continue
        out.append((w, float(m.group(1)), float(m.group(2))))
    return out


# ---------------------------------------------------------------- ASR pass

_MODEL = None
_BEAM = 1
_BATCH = 0


def _asr_init(model, device, compute_type, beam, batch):
    global _MODEL, _BEAM, _BATCH
    from faster_whisper import WhisperModel
    m = WhisperModel(model, device=device, compute_type=compute_type)
    if batch:
        from faster_whisper import BatchedInferencePipeline
        m = BatchedInferencePipeline(model=m)
    _MODEL, _BEAM, _BATCH = m, beam, batch


def _asr_one(job):
    wav, out = Path(job[0]), Path(job[1])
    try:
        kw = dict(language="en", word_timestamps=True, beam_size=_BEAM,
                  vad_filter=True)
        if _BATCH:
            kw["batch_size"] = _BATCH        # segments of ONE file, never
        else:                                # across files -- that leaks text
            kw["condition_on_previous_text"] = False
        segs, info = _MODEL.transcribe(str(wav), **kw)
        words = []
        for s in segs:
            for w in (s.words or []):
                words.append([w.word.strip(), round(w.start, 3),
                              round(w.end, 3)])
        out.write_text(json.dumps({"stem": wav.stem,
                                   "dur": round(info.duration, 3),
                                   "words": words}), encoding="utf-8")
        return wav.stem, len(words), None
    except Exception as e:                            # noqa: BLE001
        return wav.stem, 0, f"{type(e).__name__}: {e}"


def run_asr(jobs, model, device, compute_type, workers, beam, batch):
    print(f"  ASR: {len(jobs):,} recordings, {workers} worker(s), {model} "
          f"on {device}, beam {beam}"
          + (f", batch {batch}" if batch else ""), flush=True)
    done = fail = 0
    t0 = __import__("time").time()
    with ProcessPoolExecutor(max_workers=workers, initializer=_asr_init,
                             initargs=(model, device, compute_type, beam,
                                       batch)) as ex:
        for stem, nw, err in ex.map(_asr_one, jobs, chunksize=1):
            if err:
                fail += 1
                print(f"    ⚠ {stem}: {err}", file=sys.stderr)
            else:
                done += 1
                if done % 50 == 0:
                    el = __import__("time").time() - t0
                    print(f"    {done:,}/{len(jobs):,}  {done / el * 60:.1f}"
                          f"/min  eta {(len(jobs) - done) * el / done / 60:.0f}"
                          f" min", flush=True)
    print(f"  ASR done: {done:,} ok, {fail:,} failed in "
          f"{(__import__('time').time() - t0) / 60:.1f} min")
    return fail


# ---------------------------------------------------------------- scoring

def _theil_sen(x, y):
    """Median pairwise slope. ms of drift per second of audio."""
    n = len(x)
    if n < 4:
        return 0.0
    if n > 120:
        idx = np.linspace(0, n - 1, 120).astype(int)
        x, y = x[idx], y[idx]
        n = len(x)
    i, j = np.triu_indices(n, 1)
    dx = x[j] - x[i]
    ok = np.abs(dx) > 1e-6
    if not ok.any():
        return 0.0
    return float(np.median((y[j] - y[i])[ok] / dx[ok]) * 1000.0)


def _stream(words, shift):
    """(tokens, midpoints) from timed words.

    A word that expands to several tokens ("mph" -> miles an hour) spreads
    them evenly across its own span rather than stacking them all on its
    midpoint, so the asymmetry against a lab that already spells it out costs
    a fraction of a word instead of a whole one.
    """
    tok, mid = [], []
    for w, s, e in words:
        parts = norm_tokens(w)
        if not parts:
            continue
        step = (e - s) / len(parts)
        for k, t in enumerate(parts):
            tok.append(t)
            mid.append(s + (k + 0.5) * step + shift)
    return tok, mid


def _score_one(job):
    """One recording, one arm. Identical code for floor / real / shift."""
    stem, cache, tgdir, shift = job
    try:
        d = json.loads(Path(cache, f"{stem}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    tg = tg_words(Path(tgdir, f"{stem}.TextGrid"))
    if not tg or not d.get("words"):
        return None

    a_tok, a_mid = _stream(d["words"], 0.0)
    b_tok, b_mid = _stream(tg, shift)

    pairs = align(a_tok, b_tok)
    n_match = len(pairs)
    rate = n_match / max(1, min(len(a_tok), len(b_tok)))
    if n_match < MIN_MATCH or rate < MIN_RATE:
        return (stem, float(d.get("dur", 0.0)), len(a_tok), len(b_tok),
                n_match, rate, None, None, None, None, None, None, None)

    x = np.array([a_mid[i] for i, _ in pairs])
    dt = np.array([b_mid[j] for _, j in pairs]) - x
    ab = np.abs(dt)
    span = float(x[-1] - x[0]) / max(1e-6, float(d.get("dur", 0.0)) or 1.0)
    return (stem, float(d.get("dur", 0.0)), len(a_tok), len(b_tok), n_match,
            rate, float(np.percentile(ab, 90)), float(np.median(ab)),
            float(ab.max()), float((ab > TOL).mean()), float(np.median(dt)),
            _theil_sen(x, dt), min(1.0, span))


def score_arm(stems, cache, tgdir, shift, workers):
    jobs = [(s, str(cache), str(tgdir), shift) for s in stems]
    with ProcessPoolExecutor(max_workers=workers) as ex:
        return [r for r in ex.map(_score_one, jobs, chunksize=4) if r]


def _med(rows, col):
    v = [r[col] for r in rows if r[col] is not None]
    return np.array(v) if v else np.array([])


_QUANT = (10, 50, 75, 90, 99)


def _arm_line(name, rows):
    med = _med(rows, 6)
    if med.size == 0:
        return f"  {name:<7s}" + "".join(f"{'--':>9s}" for _ in _QUANT) \
            + "  0 scored"
    uns = sum(1 for r in rows if r[6] is None)
    return (f"  {name:<7s}"
            + "".join(f"{np.percentile(med, q):>9.3f}" for q in _QUANT)
            + f"  {len(med):,} scored, {uns:,} unscored")


# ---------------------------------------------------------------- self test

# Real CRS material, in both spellings: the FE writes decade plurals without
# the -ies and expands mph and %, Whisper writes digits. Used to check the
# NORMALISER; multi-token expansions make it useless as a timing fixture.
_ST_TEXT = ("now for the official national weather service forecast for the "
            "lafayette and monticello areas today mostly sunny in the morning "
            "then becoming partly cloudy highs in the upper fortys northwest "
            "winds ten to fifteen miles an hour tonight mostly clear lows in "
            "the upper twentys thursday night and friday partly cloudy chance "
            "of precipitation twenty percent saturday rain showers likely "
            "highs in the lower fiftys sunday colder lows around thirty")

_ST_ASR = ("Now for the official National Weather Service forecast for the "
           "Lafayette and Monticello areas. Today, mostly sunny in the "
           "morning, then becoming partly cloudy. Highs in the upper 40s. "
           "Northwest winds 10 to 15 mph. Tonight, mostly clear. Lows in the "
           "upper 20s. Thursday night and Friday, partly cloudy. Chance of "
           "precipitation 20%. Saturday, rain showers likely. Highs in the "
           "lower 50s. Sunday, colder. Lows around 30.")

# ⚠ The TIMING fixture must be word-for-word between the two spellings, or the
# two timelines advance at different rates and a clean case reads as drift --
# which is a bug in the fixture, not in the tool. Every substitution here is
# 1 token to 1 token.
_ST_T_LAB = ("now for the official national weather service forecast today "
             "mostly sunny then becoming partly cloudy highs in the upper "
             "fortys northwest winds ten to fifteen tonight mostly clear lows "
             "in the upper twentys thursday night and friday partly cloudy "
             "saturday rain showers likely highs in the lower fiftys sunday "
             "colder lows around thirty")

_ST_T_ASR = ("Now for the official National Weather Service forecast. Today, "
             "mostly sunny, then becoming partly cloudy. Highs in the upper "
             "40s. Northwest winds 10 to 15. Tonight, mostly clear. Lows in "
             "the upper 20s. Thursday night and Friday, partly cloudy. "
             "Saturday, rain showers likely. Highs in the lower 50s. Sunday, "
             "colder. Lows around 30.")


def _st_grid(path, words, step, slip_at=None, slip=0.0):
    """A minimal long-form TextGrid with one words tier."""
    rows, t = [], 0.5
    for k, w in enumerate(words):
        if slip_at is not None and k == slip_at:
            t += slip
        rows.append((w, t, t + step * 0.8))
        t += step
    body = [f'File type = "ooTextFile"', 'Object class = "TextGrid"', "",
            "xmin = 0.0", f"xmax = {t + 1.0}", "tiers? <exists>", "size = 1",
            "item []:", "    item [1]:", '        class = "IntervalTier"',
            '        name = "words"', "        xmin = 0.0",
            f"        xmax = {t + 1.0}",
            f"        intervals: size = {len(rows)}"]
    for k, (w, s, e) in enumerate(rows, 1):
        body += [f"        intervals [{k}]:", f"            xmin = {s:.6f}",
                 f"            xmax = {e:.6f}", f'            text = "{w}"']
    path.write_text("\n".join(body) + "\n", encoding="utf-8")


def self_test():
    """⭐ The gate must be able to fail. Four cases, one code path."""
    import shutil
    import tempfile

    fails = []
    a_tok = norm_tokens(_ST_ASR)
    b_tok = norm_tokens(_ST_TEXT)
    pairs = align(a_tok, b_tok)
    rate = len(pairs) / min(len(a_tok), len(b_tok))
    print(f"  tokenise  asr {len(a_tok)} tok, lab {len(b_tok)} tok, "
          f"{len(pairs)} matched ({rate:.2f})")
    for probe in ("fortys", "twentys", "fiftys", "fifteen", "percent",
                  "miles", "hour"):
        if probe not in a_tok:
            fails.append(f"'{probe}' did not survive ASR-side normalising")
    if rate < 0.85:
        fails.append(f"match rate {rate:.2f} on a KNOWN-good pair is too low")

    lab_w, asr_w = _ST_T_LAB.split(), _ST_T_ASR.split()
    if len(lab_w) != len(asr_w):
        fails.append(f"timing fixture is not 1:1 ({len(lab_w)} lab words vs "
                     f"{len(asr_w)} asr words) -- fix the fixture, not the tool")

    root = Path(tempfile.mkdtemp(prefix="aligndrift_st_"))
    try:
        cache, tgd = root / "cache", root / "tg"
        cache.mkdir()
        tgd.mkdir()
        step = 0.30
        words = [[w, 0.5 + k * step, 0.5 + k * step + step * 0.8]
                 for k, w in enumerate(asr_w)]
        dur = words[-1][2] + 1.0

        for name, at, slip in (("clean", None, 0.0), ("shift2", None, 0.0),
                               ("slip", 30, 5.0)):
            (cache / f"{name}.json").write_text(
                json.dumps({"stem": name, "dur": dur, "words": words}),
                encoding="utf-8")
            _st_grid(tgd / f"{name}.TextGrid", lab_w, step,
                     slip_at=at, slip=slip)

        clean = _score_one(("clean", str(cache), str(tgd), 0.0))
        shift = _score_one(("shift2", str(cache), str(tgd), 2.0))
        slipd = _score_one(("slip", str(cache), str(tgd), 0.0))
        for nm, r in (("clean", clean), ("shift2", shift), ("slip", slipd)):
            if r is None or r[6] is None:
                fails.append(f"{nm} came back UNSCORED")
        if clean and clean[6] is not None:
            print(f"  clean     p90 {clean[6]:.3f} s   med {clean[7]:.3f} s   "
                  f"slope {clean[11]:+.1f} ms/s")
            if clean[6] > 0.10:
                fails.append(f"a matching grid scored p90 {clean[6]:.3f} s, "
                             f"not ~0 -- the instrument has an offset bug")
        if shift and shift[6] is not None:
            print(f"  +2.0 s    p90 {shift[6]:.3f} s   med {shift[7]:.3f} s")
            if not 1.9 <= shift[6] <= 2.1:
                fails.append(f"a grid shifted 2.000 s scored p90 "
                             f"{shift[6]:.3f} s -- the instrument does not "
                             f"measure what it says")
        if slipd and slipd[6] is not None:
            print(f"  5 s slip  p90 {slipd[6]:.3f} s   med {slipd[7]:.3f} s   "
                  f"max {slipd[8]:.3f} s   frac>{TOL:g}s {slipd[9]:.2f}   "
                  f"slope {slipd[11]:+.1f} ms/s")
            # ⚠ the median is 0.000 here on purpose: under half the recording
            # slipped. If the GATE statistic cannot see this, the gate is a
            # decoration.
            if slipd[6] < 4.0:
                fails.append(f"a 5 s mid-file slip scored p90 {slipd[6]:.3f} s "
                             f"-- the GATE statistic is blind to the defect "
                             f"this tool exists for")
            if slipd[9] < 0.15:
                fails.append(f"only {slipd[9]:.2f} of words read as bad on a "
                             f"5 s slip -- frac_over is not counting")
    finally:
        shutil.rmtree(root, ignore_errors=True)

    if fails:
        print("\n  ⛔ SELF-TEST FAIL")
        for f in fails:
            print(f"    {f}")
        return 1
    print("\n  SELF-TEST PASS -- a matching grid reads ~0, a 2 s shift reads "
          "2 s, a 5 s slip is caught")
    return 0


def main():
    if "--self-test" in sys.argv:
        return self_test()
    ap = argparse.ArgumentParser()
    ap.add_argument("--self-test", action="store_true",
                    help="prove the instrument can fail, then exit")
    ap.add_argument("--audio", required=True,
                    help="corpus dir of <stem>.wav")
    ap.add_argument("--tg", required=True,
                    help="dir of <stem>.TextGrid")
    ap.add_argument("--cache", required=True,
                    help="dir for per-recording ASR word timings (resumable)")
    ap.add_argument("--side", choices=("real", "synth", "both"), default="real",
                    help="which stems to TEST; the floor arm always uses synth")
    ap.add_argument("--stems", default=None,
                    help="file of stems, one per line, to restrict the test arm")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--floor-sample", type=int, default=150,
                    help="synthetic recordings scored as the TRUE-match floor")
    ap.add_argument("--control-shift", type=float, default=2.0,
                    help="seconds added to every grid time in the SHIFT arm")
    ap.add_argument("--model", default="large-v3")
    ap.add_argument("--device", default="cuda")
    ap.add_argument("--compute-type", default="float16")
    ap.add_argument("--beam", type=int, default=1,
                    help="decode beam. This measures WHEN a word is said, not "
                         "which word is best; greedy is ~3x faster and the "
                         "signal is 5-25 s against a 0.2 s floor")
    ap.add_argument("--batch", type=int, default=8,
                    help="segments of ONE file decoded together; 0 disables. "
                         "This never batches ACROSS files "
                         "([[feedback_asr_batching_leaks_between_files]])")
    ap.add_argument("--asr-workers", type=int, default=3,
                    help="VRAM budget, not a core count: large-v3 at float16 "
                         "is ~3.9 GB per worker, and 4 of them pinned a 16 GB "
                         "4070 Ti SUPER at 15.8/16.4 GB and stalled")
    ap.add_argument("--no-asr", action="store_true",
                    help="score only what is cached; do not transcribe")
    ap.add_argument("--workers", type=int, default=min(24, os.cpu_count() or 4))
    ap.add_argument("--max-median", type=float, default=None,
                    help="gate: corpus median of the per-recording p90 |dt|, "
                         "s. ⚠ Left unset it is DERIVED as the FLOOR arm's "
                         "median + --max-over-floor. A hardcoded 0.20 was "
                         "below the measured 0.212 s ASR floor, so it could "
                         "never pass on any corpus -- a gate that cannot pass "
                         "is as useless as one that cannot fail")
    ap.add_argument("--max-over-floor", type=float, default=0.15,
                    help="how far above the FLOOR arm the real arm may sit")
    ap.add_argument("--max-p90", type=float, default=0.60,
                    help="gate: corpus p90 of the per-recording p90 |dt|, s")
    ap.add_argument("--drop-over", type=float, default=None,
                    help="also write the stems whose p90 |dt| exceeds this")
    ap.add_argument("--out", default=None)
    ap.add_argument("--report", default=None,
                    help="TSV of every per-recording row in the REAL arm")
    ap.add_argument("--seed", type=int, default=20260830)
    a = ap.parse_args()

    A, T, C = Path(a.audio), Path(a.tg), Path(a.cache)
    C.mkdir(parents=True, exist_ok=True)
    wavs = {p.stem: p for p in A.glob("*.wav")
            if (T / f"{p.stem}.TextGrid").is_file()}
    if not wavs:
        print(f"no <stem>.wav in {A} with a grid in {T}", file=sys.stderr)
        return 2

    real = sorted(s for s in wavs if not stem_is_synth(s))
    synth = sorted(s for s in wavs if stem_is_synth(s))
    test = {"real": real, "synth": synth, "both": sorted(wavs)}[a.side]
    if a.stems:
        keep = {ln.strip() for ln in Path(a.stems).read_text(
            encoding="utf-8").splitlines() if ln.strip()}
        test = [s for s in test if s in keep]
    if a.limit:
        test = test[:a.limit]

    rng = random.Random(a.seed)
    floor = sorted(rng.sample(synth, min(a.floor_sample, len(synth)))) \
        if synth else []
    if a.side == "synth":
        floor = [s for s in floor if s not in set(test)]

    print(f"audio: {A}")
    print(f"grids: {T}")
    print(f"  {len(real):,} real, {len(synth):,} synthetic; "
          f"testing {len(test):,} ({a.side}), floor arm {len(floor):,}\n")
    if not test:
        print("nothing to test", file=sys.stderr)
        return 2

    want = [s for s in dict.fromkeys(list(test) + list(floor))
            if not (C / f"{s}.json").is_file()]
    if want:
        if a.no_asr:
            print(f"{len(want):,} recordings have no cached ASR and --no-asr "
                  f"was given -- refusing to score a partial corpus",
                  file=sys.stderr)
            return 2
        if run_asr([(str(wavs[s]), str(C / f"{s}.json")) for s in want],
                   a.model, a.device, a.compute_type, a.asr_workers,
                   a.beam, a.batch):
            print("  ⚠ some recordings failed ASR; they are simply absent "
                  "from the arms below", file=sys.stderr)
        print()

    r_floor = score_arm(floor, C, T, 0.0, a.workers) if floor else []
    r_shift = score_arm(test, C, T, a.control_shift, a.workers)
    r_real = score_arm(test, C, T, 0.0, a.workers)
    if not r_real:
        print("no recording scored -- cannot judge this corpus", file=sys.stderr)
        return 2

    # ⭐ CONTROLS FIRST. A ceiling read after the result is not a ceiling.
    print("per-recording p90 |grid - audio|, seconds\n")
    print(f"  {'arm':<7s}" + "".join(f"{'p' + str(q):>9s}" for q in _QUANT))
    print(_arm_line("FLOOR", r_floor))
    print(_arm_line("SHIFT", r_shift))

    fm = _med(r_floor, 6)
    sm, rm = _med(r_shift, 6), _med(r_real, 6)
    floor_med = float(np.median(fm)) if fm.size else float("nan")
    lift = float(np.median(sm) - np.median(rm)) if sm.size and rm.size else 0.0
    print(f"\n  SHIFT - REAL median = {lift:+.3f} s against a "
          f"{a.control_shift:+.3f} s grid shift", end="")
    if lift < 0.6 * a.control_shift:
        print("\n  ⛔ the instrument does not see a shift it was TOLD about; "
              "nothing below is credible")
        print(_arm_line("REAL", r_real))
        return 2
    print("   the instrument discriminates")
    if fm.size:
        print(f"  FLOOR median {floor_med:.3f} s is the ASR timestamp noise on "
              f"this material -- the REAL arm cannot beat it")

    print("\n" + _arm_line("REAL", r_real))
    for t in (0.20, 0.50, 1.00, 2.00):
        n = int((rm > t).sum())
        print(f"  over {t:.2f} s: {n:>5,} ({100.0 * n / max(1, rm.size):.1f}%)")

    uns = [r for r in r_real if r[6] is None]
    if uns:
        print(f"\n  ⚠ {len(uns):,} UNSCORED (under {MIN_MATCH} matched words or "
              f"match rate under {MIN_RATE:.2f}) -- these are NOT passes; the "
              f"text may be wrong, which is vb_texttruth's question")
        for r in uns[:5]:
            print(f"      {r[0]}  asr {r[2]} tok / grid {r[3]} tok, "
                  f"{r[4]} matched ({r[5]:.2f})")

    worst = sorted((r for r in r_real if r[6] is not None),
                   key=lambda r: -r[6])[:8]
    print("\n  worst (p90 |dt| s / max s / frac over "
          f"{TOL:.2f}s / slope ms per s / dur s):")
    for r in worst:
        print(f"    {r[0]:<32s}{r[6]:>7.2f}{r[8]:>8.2f}{r[9]:>8.2f}"
              f"{r[11]:>9.1f}{r[1]:>8.1f}")

    dur = np.array([r[1] for r in r_real if r[6] is not None])
    if dur.size > 8:
        long = dur >= np.median(dur)
        print(f"\n  by length: short half median {np.median(rm[~long]):.3f} s, "
              f"long half median {np.median(rm[long]):.3f} s")

    if a.report:
        cols = ("stem\tdur\tasr_tok\ttg_tok\tmatched\trate\tp90_abs\tmed_abs\t"
                f"max_abs\tfrac_over_{TOL:g}\tmed_signed\tslope_ms_per_s\tspan")
        lines = [cols]
        for r in sorted(r_real, key=lambda r: -(r[6] if r[6] is not None else 1e9)):
            lines.append("\t".join("" if v is None else
                                   (v if isinstance(v, str) else f"{v:.4f}")
                                   for v in r))
        Path(a.report).write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"\n  wrote {len(r_real):,} rows -> {a.report}")

    if a.drop_over is not None and a.out:
        bad = [r[0] for r in r_real
               if r[6] is None or r[6] > a.drop_over]
        Path(a.out).write_text("\n".join(bad) + ("\n" if bad else ""),
                               encoding="utf-8")
        print(f"  wrote {len(bad):,} stems over {a.drop_over} s (UNSCORED "
              f"included) -> {a.out}")

    med = float(np.median(rm))
    p90 = float(np.percentile(rm, 90))
    if a.max_median is not None:
        lim, how = a.max_median, "given"
    elif fm.size:
        lim = floor_med + a.max_over_floor
        how = f"floor {floor_med:.3f} + {a.max_over_floor:.2f}"
    else:
        lim, how = 0.50, "no floor arm, fallback"
    ok = med <= lim and p90 <= a.max_p90 and not uns
    print(f"\n  GATE p90|dt| median {med:.3f} <= {lim:.3f} ({how}) and "
          f"p90 {p90:.3f} <= {a.max_p90} and 0 unscored: "
          + ("PASS" if ok else "⛔ FAIL"))
    if not ok:
        print("  ⚠ A grid that has slipped against its audio labels every unit "
              "it cuts with a neighbour's sound. Nothing downstream reports "
              "this: the grid agrees with the text, and the text is right.",
              file=sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
