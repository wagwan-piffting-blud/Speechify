#!/usr/bin/env python3
"""Map every FE word back to the word WE wrote.

THE RULE THIS ENFORCES. The canonical `.txt` is ground truth. The FE's output
is engine internals -- it is entitled to spell SKIES as `skys`, SEASONABLY as
`seasonablely`, 51 as `fifty wun` and D.C. as `dee cea`, because those are
pronunciation aids on their way to phones. What it is NOT entitled to do is
supply the IDENTITY of a word, and until now it did: the .lab is FE output, so
the TextGrid word tier is FE output, so every audit, gate list and provenance
tool has been naming words in the engine's spelling. That is how `swaneee` and
`seasonablely` ended up on a list of suspected transcription errors.

HOW THE MAPPING IS EXACT, not guessed. The FE's tagged output carries an
offset pair after each word, `(?d, N)`. `N` is the LENGTH of the source token
that produced it, and a word with NO offset pair is a continuation of the
previous source token. So:

    SKIES        -> skys(5)
    51           -> fifty(2) wun(-)
    D.C.         -> dee(4) cea(-)
    SEASONABLY   -> seasonablely(10)

Walking the two sequences together therefore recovers the source token for
every FE word, with the length as a checksum on each step. vb_fe's `_OFFPAIR`
matched this as non-capturing and threw it away.

    from vb_fesrc import fe_to_source
    pairs = fe_to_source(tagged_body, source_text)
    # -> [(fe_word, source_word, source_index), ...]
"""
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

WORD_OFF = re.compile(r"<([^(<>\s]+)\s*\(\s*(\?d|\d+)?\s*(?:,\s*(\d+))?\s*\)")
# A source token for this purpose is a run of non-space: the FE's length
# counts the token as it appears in the text, punctuation included ("D.C." is
# 4, not 2).
SRC_TOK = re.compile(r"\S+")


def fe_words_with_len(body):
    """[(fe_word, source_len or None)] in order, from a tagged-output line."""
    out = []
    for m in WORD_OFF.finditer(body):
        n = m.group(3)
        out.append((m.group(1), int(n) if n is not None else None))
    return out


def fe_to_source(body, text, strict=False):
    """[(fe_word, source_word, source_index)].

    A source_word of None means the mapping desynchronised -- returned rather
    than raised so a caller can count failures instead of losing the file.
    ⚠ `strict` makes a length mismatch fatal; use it when validating, not when
    consuming, because one odd token should not discard a recording.
    """
    toks = [(m.group(0), m.start()) for m in SRC_TOK.finditer(text)]
    out = []
    ti = -1
    for w, n in fe_words_with_len(body):
        if n is None:
            # continuation: same source token as the word before it
            if ti < 0:
                out.append((w, None, -1))
                continue
            out.append((w, toks[ti][0], ti))
            continue
        # advance to the next token whose length matches. Normally that is the
        # very next one; the search tolerates a token the FE dropped entirely
        # (it emits nothing for some punctuation-only tokens).
        j = ti + 1
        found = -1
        while j < len(toks) and j <= ti + 4:
            if len(toks[j][0]) == n:
                found = j
                break
            j += 1
        if found < 0:
            if strict:
                raise ValueError(f"no source token of length {n} near {ti} "
                                 f"for FE word {w!r}")
            out.append((w, None, -1))
            continue
        ti = found
        out.append((w, toks[ti][0], ti))
    return out


def canonical(word):
    """Source token -> a bare comparable word (case and edge punctuation)."""
    return word.strip(".,;:!?\"'()[]").lower()


# --------------------------------------------------------------------------
# Word + source-length + phones, from ONE pass over the tagged body.
#
# ⚠ Do NOT zip vb_fe.parse_word_prons() against fe_words_with_len(): the
# former SKIPS any word that produced no phones, so the two lists fall out of
# step at the first such word and every mapping after it is off by one.

_BLOCK = re.compile(
    r"<(\S+?)\s*\(\s*(?:\?d|\d+)?\s*(?:,\s*(\d+))?\s*\)\s+[^\[]*\[(.*?)\]\s*>",
    re.S)
_SYLHEAD = re.compile(r"^\.(\d)")
_SYM = re.compile(r"^([a-z]+)\(p[^)]*\)$")


def word_units(body):
    """[(fe_word, src_len|None, [(stress, phone), ...])] in order."""
    import vb_fe
    out = []
    for word, n, inner in _BLOCK.findall(body):
        stress, phones = "0", []
        for tok in inner.split():
            m = _SYLHEAD.match(tok)
            if m:
                stress = m.group(1)
                continue
            m = _SYM.match(tok)
            if not m:
                continue
            ph = m.group(1)
            if ph in vb_fe.PHONES and ph not in vb_fe.NON_SPEECH:
                phones.append((stress, ph))
        out.append((word, int(n) if n else None, phones))
    return out


def source_groups(body, text):
    """[(label, [(stress, phone), ...])] -- the words WE wrote, with the
    engine's phones.

    ⭐ THE RULE. Where our token is purely alphabetic, the label is OUR
    spelling and the phones are however many FE words it produced, joined:
    SKIES stays `skies` carrying skys's phones, MPH stays `mph` carrying
    "miles per hour". Where our token contains a digit or a period the FE's
    expansion is kept as separate labels -- `51` really is spoken as two
    words, and a dictionary key of "29.85" or "a.m." would be at the mercy of
    MFA's punctuation handling for no benefit.

    ⚠ This is the whole point of the exercise: the .txt names the word, the FE
    supplies the sounds. See feedback_txt_is_ground_truth_not_fe.
    """
    units = word_units(body)
    lens = fe_words_with_len(body)
    if len(units) != len(lens):
        # the two regexes disagree about how many words there are; fall back
        # to FE spellings rather than emit a mismatched sequence
        return [(w, ph) for w, _n, ph in units]
    toks = [m.group(0) for m in SRC_TOK.finditer(text)]

    # pass 1: attach every FE word to the source token that produced it
    tagged = []
    ti = -1
    for (w, _n0, ph), (_w2, n) in zip(units, lens):
        if n is None:
            tagged.append((ti, w, ph))          # continuation of the last one
            continue
        j, found = ti + 1, -1
        while j < len(toks) and j <= ti + 4:
            if len(toks[j]) == n:
                found = j
                break
            j += 1
        if found >= 0:
            ti = found
        tagged.append((ti if found >= 0 else -1, w, ph))

    # pass 2: collapse a source token's words into ONE label only when that
    # token is alphabetic. ⚠ Merging unconditionally made `D.C.` come out as a
    # single `dee` carrying "d iy s iy", and `29.85` as `twenty` carrying five
    # words of phones -- a label that lies about how long it is.
    out = []
    i = 0
    while i < len(tagged):
        si = tagged[i][0]
        j = i
        while j < len(tagged) and tagged[j][0] == si:
            j += 1
        src = canonical(toks[si]) if 0 <= si < len(toks) else ""
        alpha = bool(src) and all(c.isalpha() or c in "'-" for c in src)
        if alpha:
            ph = [p for _s, _w, pp in tagged[i:j] for p in pp]
            out.append((src, ph))
        else:
            out.extend((w, pp) for _s, w, pp in tagged[i:j])
        i = j
    return out


# --------------------------------------------------------------------------
# Parallel tagged-output driver.
#
# ⚠ FE realisation has to come from spfy_synth. `spfy_fe_text2tagged.exe`
# renders `mph` as letters where the synth says "miles per hour", and a .lab
# written from the wrong binary describes audio that does not exist.
#
# ⚠⚠ EVERY WORKER NEEDS ITS OWN OUTPUT WAV. spfy_synth writes one, and a
# shared path means 24 processes truncating the same file -- which does not
# error, it just corrupts whichever render loses the race.

_SYNTH = Path(r"/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth")


def _tagged_one(job):
    i, text, vin, vdb, vcf = job
    env = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    env["SPFY_ETAGS_DUMP"] = "1"
    out = Path(tempfile.gettempdir()) / f"_fesrc_{os.getpid()}_{i}.wav"
    try:
        r = subprocess.run([str(_SYNTH), vin, vdb, vcf, text, str(out)],
                           capture_output=True, text=True, env=env,
                           check=False, timeout=300)
        for line in r.stderr.splitlines():
            if "tagged output" in line:
                return i, line.split(":", 1)[1]
        return i, ""
    finally:
        try:
            out.unlink()
        except OSError:
            pass


def tagged_bodies(texts, vin, vdb, vcf, workers=None):
    """One tagged-output line per text, in order, computed in parallel."""
    texts = list(texts)
    if not texts:
        return []
    workers = workers or min(24, (os.cpu_count() or 4))
    jobs = [(i, t, str(vin), str(vdb), str(vcf))
            for i, t in enumerate(texts)]
    out = [""] * len(texts)
    with ProcessPoolExecutor(max_workers=workers) as ex:
        for i, body in ex.map(_tagged_one, jobs, chunksize=1):
            out[i] = body
    return out


if __name__ == "__main__":
    import time
    from collections import Counter

    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    V = Path(r"/home/wags/Documents/Speechify/reveng/en-US/crsmaraA")
    TXT = Path(r"/home/wags/Documents/Speechify/reveng/en-US/donnart"
               r"/output/audio")

    files = sorted(p for p in os.listdir(TXT) if p.endswith(".txt"))
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else 40
    files = files[:limit]
    texts = [(TXT / fn).read_text(encoding="utf-8", errors="replace")
             for fn in files]
    t0 = time.time()
    bodies = tagged_bodies(texts, V / "crsmaraA.vin", V / "crsmaraA8.vdb",
                           V / "crsmaraA.vcf")
    el = time.time() - t0
    print(f"{len(files)} recordings through the FE in {el:.1f}s "
          f"({len(files)/max(el,1e-9):.1f}/s, "
          f"{min(24, os.cpu_count() or 4)} workers)")

    n_w = n_ok = n_bad = 0
    differ = Counter()
    for text, body in zip(texts, bodies):
        if not body:
            continue
        for w, src, _i in fe_to_source(body, text):
            n_w += 1
            if src is None:
                n_bad += 1
                continue
            n_ok += 1
            if canonical(src) != w.lower():
                differ[(w, canonical(src))] += 1
    print(f"{limit} recordings, {n_w:,} FE words")
    print(f"  mapped to a source token: {n_ok:,} "
          f"({100.0*n_ok/max(n_w,1):.2f}%)   unmapped: {n_bad:,}")
    print(f"  FE spelling differs from ours on {sum(differ.values()):,} "
          f"({100.0*sum(differ.values())/max(n_ok,1):.1f}%), "
          f"{len(differ):,} distinct pairs")
    # Numeric and abbreviation expansion is the FE doing its job and nobody
    # was ever confused by it. The dangerous rewrites are the ones where the
    # source is an ordinary WORD, because those look like corpus defects: a
    # list of "suspect rare words" built from FE output contained `swaneee`
    # and `seasonablely`, which we never wrote.
    alpha = {k: v for k, v in differ.items() if k[1].isalpha()}
    print(f"\n  ⭐ rewrites where OUR token is a WORD -- "
          f"{sum(alpha.values()):,} tokens, {len(alpha):,} pairs:")
    for (w, s), c in sorted(alpha.items(), key=lambda kv: -kv[1])[:28]:
        print(f"    {c:>5}  FE {w:<18} <- ours {s}")
