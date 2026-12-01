#!/usr/bin/env python3
"""Words in the CANONICAL text that are neither English nor a real place.

`output/audio/*.txt` is the authoritative text for the whole pipeline: text ->
FE -> .lab -> MFA -> TextGrid -> unit label. A word Whisper invented there is
not a transcription error that stays in a transcript -- it becomes a
pronunciation, then a set of half-phone labels, and those labels are wrong for
the audio underneath them. `tukankere` and `tupacari` are both Tucumcari;
`monterio` is Montario Point.

⚠ THREE THINGS LOOK ALIKE AND ONLY ONE IS A DEFECT.

  ASR junk        `toozigoot` for Tuzigoot -- fix it, it is wrong
  a real place    `accomac`, `alki`, `delmarva` -- rare, not in any word list,
                  and perfectly correct
  FE output       `skys`, `wun`, `dee cea`, `swaneee`, `seasonablely` -- the
                  engine's own normaliser, verified by asking spfy_synth
                  directly. These appear in .lab, NOT in .txt, so scanning the
                  canonical text keeps them out of the way entirely.

So this reports CANDIDATES with their context and never edits anything. A
human decides, and the decision goes in data/vb_donna_text_edits.json, which
is re-applied from `text_orig/` every run.

⚠ `text_orig/` is NOT clean either -- the junk predates it, so reverting does
not help. It has to be corrected by rule.

    python vb_textjunk.py [--dir DIR] [--min N]
"""
import argparse
import json
import os
import re
import sys
from collections import Counter, defaultdict

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

GAZ = r"/mnt/d/laragon/www/eas-tools/warngen/data"
TXT = (r"/home/wags/Documents/Speechify/reveng/en-US/donnart"
       r"/output/audio")
NLTK = r"/home/wags/nltk_data"
TOKEN = re.compile(r"[A-Za-z][A-Za-z'\-]*")


def load_known():
    import nltk
    nltk.data.path.insert(0, NLTK)
    from nltk.corpus import brown, words as nltk_words
    known = {w.lower() for w in nltk_words.words()}
    known |= {w.lower() for w, _t in brown.tagged_words()}
    # every gazetteer token, INCLUDING the generic ones -- here the question
    # is "could this be a real name", not "is this word a place name", so the
    # stoplist that vb_wordrisk needs would only cause false alarms.
    for fn, key in (("us_cities.json", None), ("us_counties.geojson", None)):
        p = os.path.join(GAZ, fn)
        if not os.path.exists(p):
            continue
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        names = ([c["name"] for c in d["cities"]] if "cities" in d
                 else [ft["properties"]["name"] for ft in d["features"]])
        for nm in names:
            known |= {t.lower() for t in TOKEN.findall(nm)}
    return known


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=TXT)
    ap.add_argument("--min", type=int, default=1)
    ap.add_argument("--tsv", default=r"/home/wags/ctmp/textjunk.tsv")
    a = ap.parse_args()

    known = load_known()
    print(f"reference vocabulary: {len(known):,} tokens "
          f"(English + every gazetteer name token)")

    occ = Counter()
    where = defaultdict(list)
    files = [f for f in sorted(os.listdir(a.dir)) if f.endswith(".txt")]
    for fn in files:
        with open(os.path.join(a.dir, fn), encoding="utf-8",
                  errors="replace") as f:
            body = f.read()
        for m in TOKEN.finditer(body):
            w = m.group(0).lower().strip("-'")
            if len(w) < 3:
                continue
            occ[w] += 1
            if w not in known and len(where[w]) < 2:
                s = max(0, m.start() - 42)
                where[w].append((fn, " ".join(
                    body[s:m.end() + 30].replace("\n", " ").split())))

    unk = sorted(((occ[w], w) for w in occ if w not in known), reverse=True)
    tot = sum(occ.values())
    print(f"{len(files):,} files, {tot:,} word tokens, "
          f"{len(occ):,} distinct")
    print(f"  {len(unk):,} distinct words are in NEITHER English nor the "
          f"gazetteer ({sum(c for c, _w in unk):,} tokens, "
          f"{100.0*sum(c for c,_w in unk)/max(tot,1):.2f}%)\n")
    print(f"  {'n':>4}  {'word':<18} first context")
    for c, w in unk:
        if c < a.min:
            continue
        ctx = where[w][0][1] if where[w] else ""
        print(f"  {c:>4}  {w:<18} …{ctx}…")

    with open(a.tsv, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("word\toccurrences\tfile\tcontext\n")
        for c, w in unk:
            for fn, ctx in where[w]:
                fh.write(f"{w}\t{c}\t{fn}\t{ctx}\n")
    print(f"\n  wrote {a.tsv}")
    print(f"  ⚠ candidates only. A rare REAL place name looks identical here; "
          f"decide by ear or by the recording, then add a `word` rule to "
          f"data/vb_donna_text_edits.json.")


if __name__ == "__main__":
    main()
