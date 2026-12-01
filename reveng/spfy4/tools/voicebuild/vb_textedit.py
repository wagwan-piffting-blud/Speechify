#!/usr/bin/env python3
"""Apply text corrections from a rule store. EDITS ARE DATA, NOT MUTATIONS.

The corpus text is the source of every phone label: text -> FE -> .lab -> MFA
-> TextGrid -> unit. So a wrong word is wrong phones, and one systematic ASR
error costs the same mistake in every recording containing it -- `tithe` for
TIDE is 183 tokens across ~50 recordings from a single mishearing.

⚠ PRISTINE TEXT IS KEPT AND EDITS ARE RE-APPLIED FROM IT EVERY TIME. The first
run copies each .txt to `text_orig/`; every later run starts from those. So
rules can be added, changed or removed without compounding, a bad rule is
undone by deleting it, and the store -- not the corpus -- is the thing under
review. This mirrors how the pairing work already keeps hand decisions in
`wayback_review_decisions.json` rather than in the files.

Rule kinds:

    {"kind":"word",   "from":"tithe", "to":"tide"}        whole word, any case
    {"kind":"phrase", "from":"drisland", "to":"drizzle and"}
    {"kind":"text",   "recording":"<stem>", "to":"full replacement text"}
    {"kind":"regex",  "from":"(\\w+) (Chance)\\b", "to":"\\1. \\2"}
    {"kind":"caps"}                                      ALL CAPS -> sentence case

`regex` is a raw pattern with backreferences in `to`; it exists because a
dropped sentence boundary is POSITIONAL -- "sunny Temperature 60" needs a period
inserted, which no from/to pair can express without one rule per bigram.
CASE-SENSITIVE, unlike word/phrase, because capitalisation IS the signal that a
boundary was dropped.

`caps` lowercases runs of 2+ consecutive ALL-CAPS words and restores sentence
capitals. The FE is case-insensitive -- verified, byte-identical tagged output
for "SOUTHWEST WINDS TO 30 KNOTS." and its lowercase form -- so this is for
human readability and consistency with the IEM products, not for the engine.

`scope` is optional: omit for every recording, or give a list of stems.

    python vb_textedit.py                 # dry run: what would change
    python vb_textedit.py --apply
    python vb_textedit.py --revert        # back to pristine, keeps the store
"""
import argparse
import json
import os
import re
import shutil
import sys
from collections import Counter
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import DATA, REPO  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

OUT = REPO / "reveng" / "en-US" / "donnart" / "output"
AUDIO = OUT / "audio"
ORIG = OUT / "text_orig"
STORE = DATA / "vb_donna_text_edits.json"


def load_store(path):
    if not path.is_file():
        return {"rules": []}
    return json.loads(path.read_text(encoding="utf-8"))


# The lookbehind exempts an INTENTIONAL second period after a meridian.
# "6:55 P.M.. Moonrise" is the only way to make the FE break there: it treats
# an abbreviation's period as part of the word, so "P.M. Moonrise" stays one
# phrase with no pau(p350). Everything else -- ",," and friends -- still
# collapses, because that kind IS accidental and does insert silence.
_DUP_PUNCT = re.compile(r"(?<![AP]\.M)([,;:.!?])\s*(?=[,;:.!?])")
_SPACE_PUNCT = re.compile(r"\s+([,;:.!?])")


def tidy(text):
    """Collapse punctuation a substitution may have doubled.

    ⚠ THIS IS NOT COSMETIC. Punctuation is a phone-stream edit: a comma makes
    the front end emit a PAU PAIR (measured -- 43 phones/2 pau becomes 45/4),
    so `26 mph, gusting` corrected to `26 miles an hour,, gusting` would
    insert silence she never spoke and shift every following unit's context.

    A replacement ending in a comma against text that already had one is the
    easy way to do that by accident, so it is repaired here rather than left
    to whoever reads the diff.
    """
    out = _DUP_PUNCT.sub("", text)
    out = _SPACE_PUNCT.sub(r"\1", out)
    return out


def _replace_nth(text, src, dst, n):
    """Replace only the n-th (0-based) whole-word occurrence of `src`."""
    pat = re.compile(r"\b" + re.escape(src) + r"\b", re.IGNORECASE)
    out, last, k = [], 0, 0
    for m in pat.finditer(text):
        if k == n:
            out.append(text[last:m.start()])
            out.append(dst)
            last = m.end()
            k += 1
            break
        k += 1
    if last == 0:
        return text, 0
    out.append(text[last:])
    return "".join(out), 1


def apply_rules(text, stem, rules, tally):
    # ⚠ `nth` RULES FIRST, AND THEIR INDICES ARE COUNTED ON PRISTINE TEXT.
    # A word rule that fires earlier would change how many occurrences are
    # left, so "the 3rd mph" would silently mean a different one.
    for r in rules:
        if r.get("kind") != "nth" or r.get("recording") != stem:
            continue
        text, n = _replace_nth(text, r.get("from", ""), r.get("to", ""),
                               int(r.get("index", 0)))
        if n:
            tally[f"{r['from']}[{r['index']}] -> {r['to']}"] += 1
    for r in rules:
        if r.get("kind") == "nth":
            continue
        scope = r.get("scope")
        if scope and stem not in scope:
            continue
        kind = r.get("kind", "word")
        if kind == "text":
            if r.get("recording") == stem:
                tally[f"text:{stem}"] += 1
                text = r["to"]
            continue
        if kind == "caps":
            text, n = _sentence_case(text, set(r.get("keep") or ()))
            if n:
                tally["caps -> sentence case"] += n
            continue
        src, dst = r.get("from", ""), r.get("to", "")
        if not src:
            continue
        if kind == "regex":
            # CASE-SENSITIVE on purpose: capitalisation is the evidence that a
            # sentence boundary was dropped, so folding case would destroy the
            # signal the rule keys on.
            text, n = re.subn(src, dst, text)
            if n:
                tally[f"regex {src[:28]}"] += n
            continue
        pat = (r"\b" + re.escape(src) + r"\b") if kind == "word" \
            else re.escape(src)
        text, n = re.subn(pat, dst, text, flags=re.IGNORECASE)
        if n:
            tally[f"{src} -> {dst}"] += n
    return text


_CAPTOK = re.compile(r"\b[A-Z][A-Z'’.-]+\b")


def _sentence_case(text, keep=()):
    """ALL-CAPS -> sentence case, preserving the abbreviations in `keep`.

    Runs alone are not enough. Earlier normalisation already lowercased parts
    of these bulletins, so the shouting survives as ISOLATED tokens between
    lowercase ones -- "Southwest WINDS 5 TO 10 knots" has no run of two. Every
    all-caps token is therefore lowered unless it is listed in `keep`, which is
    data in the rule rather than a guess: on this corpus the split is 10
    ordinary words (TO, WINDS, FEET, SEAS...) against 3 real abbreviations
    (BWI, PA, KUBINA), and only the latter must survive.
    """
    n = [0]
    keep = {k.upper() for k in keep}

    def lower(m):
        w = m.group(0)
        if w.upper().strip(".'-") in keep:
            return w
        n[0] += 1
        return w.lower()

    out = _CAPTOK.sub(lower, text)

    # Restore the capital at the start and after sentence punctuation -- but
    # NOT after an abbreviation's period. "The 9 a.m. area weather..." must not
    # become "...a.m. Area...": that is wrong to read, and worse, it forges the
    # very capitalisation the punctuation rule uses as evidence that a sentence
    # boundary was dropped.
    def cap(m):
        before, sep, ch = m.group(1), m.group(2), m.group(3)
        if _ABBREV.search(before + "."):
            return m.group(0)
        return before + "." + sep + ch.upper()

    # \S+ must be GREEDY. Non-greedy matched the empty string, so `before` was
    # always "" and the abbreviation test never saw the token -- which is why
    # "7.15 p.m. this evening" still became "... p.m. This evening".
    out = re.sub(r"(\S+)\.(\s+)([a-z])", cap, out)
    out = re.sub(r"^(\s*)([a-z])",
                 lambda m: m.group(1) + m.group(2).upper(), out)
    return out, n[0]


# a.m. / p.m. / d.c. / u.s. -- single letters joined by dots -- plus the
# ordinary title abbreviations. Their period ends a word, not a sentence.
_ABBREV = re.compile(r"(?:^|\s)(?:[A-Za-z]\.)+$|"
                     r"(?:^|\s)(?:st|mt|ft|dr|jr|sr|rd|ave|no|vs)\.$",
                     re.IGNORECASE)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--revert", action="store_true")
    ap.add_argument("--store", default=str(STORE))
    a = ap.parse_args()

    store_p = Path(a.store)
    ORIG.mkdir(parents=True, exist_ok=True)

    txts = [p for p in sorted(AUDIO.glob("*.txt"))
            if not p.stem.startswith("rvc_")]
    # Snapshot pristine text once, before anything is ever rewritten.
    n_new = 0
    for p in txts:
        o = ORIG / p.name
        if not o.is_file():
            shutil.copy2(p, o)
            n_new += 1
    if n_new:
        print(f"snapshotted {n_new:,} pristine texts -> {ORIG}")

    if a.revert:
        n = 0
        for o in sorted(ORIG.glob("*.txt")):
            t = AUDIO / o.name
            if t.is_file() and t.read_bytes() != o.read_bytes():
                shutil.copy2(o, t)
                n += 1
        print(f"reverted {n:,} recordings to pristine text")
        return 0

    store = load_store(store_p)
    rules = store.get("rules", [])
    if not rules:
        print(f"no rules in {store_p}\n"
              f"add e.g. "
              f'{{"kind":"word","from":"tithe","to":"tide"}}')
        return 0
    print(f"{len(rules)} rule(s) from {store_p}")

    tally = Counter()
    changed = []
    for p in txts:
        src = (ORIG / p.name).read_text(encoding="utf-8", errors="replace")
        new = apply_rules(src, p.stem, rules, tally)
        # ⚠ ONLY REPAIR WHAT THE RULES INTRODUCED. Running `tidy` over the
        # whole text also normalised punctuation that was in the PRISTINE
        # source -- 8 files' worth -- which is silently rewriting original
        # data under cover of a substitution guard. Pre-existing oddities are
        # hers to keep unless a rule says otherwise; they are counted and
        # reported instead.
        if new != src:
            had = len(_DUP_PUNCT.findall(src))
            now = len(_DUP_PUNCT.findall(new))
            if now > had:
                new = tidy(new)
                tally["(doubled punctuation from a rule, repaired)"] += 1
            elif had:
                tally["(pre-existing doubled punctuation, LEFT ALONE)"] += 1
        if new.upper() != src:
            changed.append(p.stem)
            if a.apply:
                p.write_text(new.upper(), encoding="utf-8")

    print(f"\n  {'rule':<34s} {'hits':>6s}")
    for k, v in tally.most_common():
        print(f"  {k:<34s} {v:6d}")
    print(f"\n{len(changed):,} recordings affected")

    if not a.apply:
        print("dry run -- nothing written. Re-run with --apply")
        return 0

    # ⚠ THE TEXT IS ONLY THE FIRST LINK. Everything derived from it is now
    # stale for these recordings, and a rebuild that skips this will label the
    # audio with the OLD words while claiming the new text.
    lst = OUT / "text_edited_stems.txt"
    lst.write_text("\n".join(changed) + "\n", encoding="utf-8")
    print(f"\nwrote the changed list -> {lst}")
    print("Now regenerate what depends on the text, for THESE stems:")
    print("  1. vb_relabel.py     .lab  (FE-realized words, MFA's input)")
    print("  2. MFA align         .TextGrid   <- only the changed files")
    print("  3. vb_fecap.py       .fe   (phone truth)")
    print("  4. vb_spcap.py       .sp   (engine slot targets)")
    print("  5. build_voice.ps1 -Voice donnart")
    return 0


if __name__ == "__main__":
    sys.exit(main())
