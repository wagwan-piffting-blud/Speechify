#!/usr/bin/env python3
"""Give MFA the engine's pronunciations instead of letting it guess ours.

MFA aligns against a dictionary. For a word it does not know it invents a
pronunciation with its G2P, and for a word it does know it uses ITS
pronunciation, not ours. Either way the phones it lines up may not be the
phones in the audio -- and the coverage half of this corpus is deliberately
made of the rarest words in the language, which is exactly where a dictionary
is least likely to agree.

Measured on the 400-file ground-truth set before this existed: the carrier
lines, which are three words of which one is rare, scattered at 25.4 ms while
ordinary prose scattered at 11.5 ms. The rare word is the difference.

So the dictionary is built from what the engine DID, taken from the tagged
output of the actual corpus lines rather than from citation forms. A word that
the FE pronounced two ways in context gets both entries and MFA picks per
utterance.

Phone set is english_us_arpa's -- stressed ARPAbet -- because that is a
mapping our inventory makes exactly, one phone at a time, with no IPA
guesswork. `dx` becomes T and the syllabics become AH0 + sonorant, which is
the same collapse `build_voice_pipeline._PHONE_NORM` applies downstream.

    python vb_dict.py                      # from the assembled corpus
    python vb_dict.py --labs <dir>         # from a directory of .lab files
"""
import argparse
import json
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import DATA  # noqa: E402
import vb_fe  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

CORPUS = DATA / "vb_corpus.json"
OUT = DATA / "vb_jill.dict"

# Vowels take a stress digit; english_us_arpa treats AA0/AA1/AA2 as three
# distinct phones and rejects a bare AA.
VOWEL = {
    "aa": "AA", "ae": "AE", "ah": "AH", "ao": "AO", "aw": "AW",
    "ay": "AY", "eh": "EH", "er": "ER", "ey": "EY", "ih": "IH",
    "iy": "IY", "ow": "OW", "oy": "OY", "uh": "UH", "uw": "UW",
}
# ax and ix are the FE's reduced vowels. They are unstressed by definition,
# so their stress marker is ignored rather than trusted.
REDUCED = {"ax": "AH0", "ix": "IH0"}
# The syllabics carry their own nucleus; ARPAbet spells that out.
SYLLABIC = {"el": ["AH0", "L"], "en": ["AH0", "N"]}
CONS = {
    "b": "B", "ch": "CH", "d": "D", "dh": "DH", "dx": "T", "f": "F",
    "g": "G", "hh": "HH", "jh": "JH", "k": "K", "l": "L", "m": "M",
    "n": "N", "ng": "NG", "p": "P", "r": "R", "s": "S", "sh": "SH",
    "t": "T", "th": "TH", "v": "V", "w": "W", "y": "Y", "z": "Z",
    "zh": "ZH",
}


def to_arpa(pron):
    """[(stress, phone)] -> ARPAbet tokens, or None if anything is unmapped."""
    out = []
    for stress, ph in pron:
        if ph in VOWEL:
            out.append(VOWEL[ph] + (stress if stress in "012" else "0"))
        elif ph in REDUCED:
            out.append(REDUCED[ph])
        elif ph in SYLLABIC:
            out.extend(SYLLABIC[ph])
        elif ph in CONS:
            out.append(CONS[ph])
        else:
            return None
    return out or None


# ⭐ THE ENGINE'S OWN PHONE SET, UNCOLLAPSED -- the VCF calls it `swi_plus_ix`.
#
# WHY THIS MODE EXISTS. Aligning in english_us_arpa means MFA can NEVER emit
# ax, ix, dx, el or en, because that inventory does not contain them. The unit
# table does. So table-vs-aligner comparison is impossible by construction:
# every reduced vowel and every flap scores as a disagreement no matter what is
# in the audio, and that is most of what an audit would want to check.
# Measured on crsmara: collapsing both sides moved the "mislabel rate" 66.5% ->
# 73.8%, with the reconciled pairs being exactly ix->ih, ax->ah, dx->t, el->l,
# en->n and nothing else.
#
# ⚠ english_us_arpa's ACOUSTIC MODEL cannot be used with these phones -- it has
# no models for them. A swi dictionary requires training an acoustic model on
# this corpus (mfa train), which is why the arpa path stays the default.
#
# ⚠ Stress is still carried on full vowels: MFA treats `IY1` and `IY0` as one
# phone only if the dictionary says so, and keeping them distinct matches what
# the FE actually emitted.
def to_swi(pron):
    """[(stress, phone)] -> the FE's phones, verbatim apart from stress tags."""
    out = []
    for stress, ph in pron:
        if ph in VOWEL:
            out.append(ph.upper() + (stress if stress in "012" else "0"))
        elif ph in REDUCED:
            out.append(ph.upper() + "0")      # AX0 / IX0, kept distinct
        elif ph in SYLLABIC or ph in CONS:
            out.append(ph.upper())            # EL, EN, DX survive
        else:
            return None
    return out or None


def corpus_lines(labs):
    if labs:
        d = Path(labs)
        return [p.read_text(encoding="utf-8", errors="replace").strip()
                for p in sorted(d.glob("*.lab"))]
    rows = json.loads(CORPUS.read_text(encoding="utf-8"))["rows"]
    return [r["text"] for r in rows]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--labs", default=None)
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--workers", type=int,
                    default=min(24, os.cpu_count() or 4))
    ap.add_argument("--fe-dir", default=None,
                    help="directory of <id>.fe sidecars from vb_fecap.py -- "
                         "the exact stream the renders used")
    ap.add_argument("--vcf", default=None,
                    help="voice VCF naming the FE image. REQUIRED for a "
                         "dictionary that matches the audio; the default FE "
                         "differs on 48.7%% of words")
    ap.add_argument("--phoneset", default="arpa", choices=("arpa", "swi"),
                    help="arpa = english_us_arpa's inventory, usable with the "
                         "PRETRAINED model (default). swi = the engine's own "
                         "`swi_plus_ix` phones, keeping ax/ix/dx/el/en -- the "
                         "only way an aligner label can be compared with a "
                         "unit-table label, but it REQUIRES training an "
                         "acoustic model, since no pretrained model has these "
                         "phones")
    ap.add_argument("--canonical", action="store_true",
                    help="⭐ key entries on OUR word from the .txt, carrying "
                         "the ENGINE's phones -- `skies` -> S K AY1 Z rather "
                         "than an entry called `skys`. Where our token "
                         "produced several FE words their phones are joined, "
                         "so `mph` is one entry pronounced 'miles per hour'. "
                         "Must match how vb_relabel.py --canonical wrote the "
                         ".lab, or MFA sees a word its dictionary lacks")
    a = ap.parse_args()
    xlate = to_swi if a.phoneset == "swi" else to_arpa
    if a.canonical:
        if not a.fe_dir:
            print("--canonical needs --fe-dir (the .fe sidecars carry the "
                  "tagged line; the .txt beside them is the source text)",
                  file=sys.stderr)
            return 1
        from vb_fesrc import source_groups
        feps = sorted(Path(a.fe_dir).glob("*.fe"))
        if not feps:
            print(f"no .fe sidecars in {a.fe_dir}", file=sys.stderr)
            return 1
        per_line, no_txt = [], 0
        for p in feps:
            t = p.with_suffix(".txt")
            if not t.is_file():
                no_txt += 1
                continue
            per_line.append(source_groups(
                p.read_text(encoding="utf-8", errors="replace"),
                t.read_text(encoding="utf-8", errors="replace")))
        print(f"{len(per_line):,} sidecars, keyed on the canonical .txt word")
        if no_txt:
            # ⚠ Skipping is deliberate: without the source text there is no
            # canonical word, and silently falling back to the FE spelling
            # would put a `skys` entry in a dictionary the .lab never uses.
            print(f"  ⚠ {no_txt:,} sidecar(s) had no .txt beside them and "
                  f"were SKIPPED -- their words will be missing from the "
                  f"dictionary and MFA will fail on them, loudly")
    elif a.fe_dir:
        # Best source: the synth's own tagged line for each render, so the
        # dictionary describes the audio rather than an approximation of it.
        feps = sorted(Path(a.fe_dir).glob("*.fe"))
        if not feps:
            print(f"no .fe sidecars in {a.fe_dir}; run vb_fecap.py first",
                  file=sys.stderr)
            return 1
        print(f"{len(feps):,} .fe sidecars <- the synth's own phone stream")
        per_line = [vb_fe.parse_word_prons(
            p.read_text(encoding="utf-8", errors="replace")) for p in feps]
    elif a.vcf:
        lines = corpus_lines(a.labs)
        print(f"{len(lines):,} lines -> asking the VOICE's FE ...")
        per_line = vb_fe.word_prons(lines, workers=a.workers, vcf=a.vcf)
    else:
        print("refusing: pass --fe-dir (best) or --vcf. A dictionary from the "
              "default FE describes phones the renders do not contain.",
              file=sys.stderr)
        return 1

    variants = defaultdict(Counter)
    unmapped = Counter()
    for prons in per_line:
        for word, pron in prons:
            toks = xlate(pron)
            if toks is None:
                unmapped[word] += 1
                continue
            variants[word][" ".join(toks)] += 1

    if unmapped:
        print(f"  ⚠ {len(unmapped)} words used a phone with no {a.phoneset} "
              f"mapping: {list(unmapped)[:8]}")

    # A variant seen once in 40,000 lines is far more likely to be a parse
    # slip than a real alternation, and every spurious variant is another
    # wrong path MFA is allowed to choose.
    MIN_SHARE = 0.02
    n_entries = n_words = 0
    out = Path(a.out)
    with out.open("w", encoding="utf-8", newline="\n") as fh:
        for word in sorted(variants):
            counts = variants[word]
            total = sum(counts.values())
            keep = [p for p, c in counts.most_common()
                    if c / total >= MIN_SHARE]
            keep = keep or [counts.most_common(1)[0][0]]
            n_words += 1
            for pron in keep:
                fh.write(f"{word}\t{pron}\n")
                n_entries += 1

    multi = sum(1 for w in variants
                if len([p for p, c in variants[w].items()
                        if c / sum(variants[w].values()) >= MIN_SHARE]) > 1)
    print(f"\n  {n_words:,} words, {n_entries:,} entries "
          f"({multi:,} with more than one pronunciation)")
    print(f"  wrote {out}")
    if a.phoneset == "swi":
        phones = sorted({p for w in variants for v in variants[w]
                         for p in v.split()})
        print(f"  phone inventory: {len(phones)} symbols")
        extra = [p for p in phones
                 if p.rstrip("012") in ("AX", "IX", "DX", "EL", "EN")]
        print(f"  ⭐ symbols english_us_arpa CANNOT emit: {extra}")
        print(f"\n  ⚠ NO pretrained model has these phones -- TRAIN one on "
              f"this corpus:")
        print(f"    mfa train <corpus> \"{out}\" <model.zip> "
              f"--output_directory <tg_out> --single_speaker --clean -j 20")
    else:
        print(f"\n  align with the ARPAbet model, not the IPA one:")
        print(f"    mfa align <corpus> \"{out}\" english_us_arpa <out> "
              f"--single_speaker --clean -j 20")
    return 0


if __name__ == "__main__":
    sys.exit(main())
