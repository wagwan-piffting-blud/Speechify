#!/usr/bin/env python3
"""Words that END IN A SYLLABIC /l/, verified through the FE, for gap-filling.

"international" comes out "internation-": its final syllabic /l/ is 60 ms
where jill's is 217, chosen from a pool of 2. The engine plays segmentation
verbatim (engine fact 1), so nothing can lengthen a unit that is too short --
the only fix is to OWN a longer one, which means new material.

⚠ THE DICTIONARY DOES NOT DECIDE THIS, THE FE DOES. `synth_bodies` documents
the reduction `ax l` -> `el`, and it happens during synthesis, not lookup. A
word whose dictionary entry ends `AH0 L` may still come out as `ax l`, and a
word that ends plain `L` may reduce. So the stock dictionary is used ONLY to
propose candidates and every one is then probed through the FE of the voice
that will render it, exactly as vb_phrasegen does.

⚠ RANKED BY BROWN FREQUENCY, not by dictionary order. The stock dictionary is
208k entries and its tail is unusable -- proper nouns, archaisms and OCR
debris. A word jill renders badly is worse than no word at all, because the
RVC conversion will faithfully carry the badness into the inventory.

⚠ RIGHT CONTEXT IS THE ACTUAL SCARCITY. We have 918 `el` units; what we lack
is `el` in the contexts "international" needs. `--report` prints our existing
per-word coverage so the list can be aimed at contexts rather than at the
phone, which is the mistake the 24,341-unit gap-fill made (see
project_rvc_gapfill_negative).

    py vb_elwords.py --report                    # what we already have
    py vb_elwords.py --probe 400 --write         # -> data/vb_el_wordlist.txt
"""
import argparse
import os
import re
import sys
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import DATA        # noqa: E402
import vb_listen as L         # noqa: E402
import vb_fe                  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

STOCK = (r"/home/wags/Documents/MFA/pretrained_models/dictionary"
         r"/english_us_arpa.dict")
BROWN = os.path.join(os.environ.get("APPDATA", ""), "nltk_data", "corpora",
                     "brown")
OURS = DATA / "vb_donna.dict"

VOWELS = set("AA AE AH AO AW AY EH ER EY IH IX IY OW OY UH UW".split())
WORD_RE = re.compile(r"^[a-z]+$")

# Brown tag prefix -> the [SECTION] vb_phrasegen expects.
TAGMAP = {"NN": "NOUN", "NNS": "NOUNS", "JJ": "ADJ", "VB": "VERB",
          "RB": "ADV"}


def bare(p):
    return "".join(c for c in p if not c.isdigit()).upper()


def load_stock(path):
    out = {}
    with open(path, encoding="utf-8", errors="replace") as fp:
        for line in fp:
            parts = line.split()
            if len(parts) < 2:
                continue
            w = parts[0].lower()
            # ⚠ THE STOCK DICTIONARY CARRIES PROBABILITY COLUMNS before the
            # pronunciation; take the trailing run of phone-looking tokens.
            ph = [t for t in parts[1:] if t[:1].isalpha()]
            if ph and w not in out:
                out[w] = ph
    return out


def brown_freq(root):
    """word -> (count, dominant Brown tag). Read from the raw files so this
    does not need nltk installed in whichever interpreter runs it."""
    freq, tags = Counter(), defaultdict(Counter)
    if not os.path.isdir(root):
        return freq, tags
    for name in sorted(os.listdir(root)):
        p = os.path.join(root, name)
        if not os.path.isfile(p) or name.startswith("CONTENTS") \
                or name in ("README", "cats.txt"):
            continue
        with open(p, encoding="latin-1") as fp:
            for line in fp:
                for tok in line.split():
                    w, _, t = tok.rpartition("/")
                    w = w.lower()
                    if w and WORD_RE.match(w):
                        freq[w] += 1
                        tags[w][t.split("-")[0].split("+")[0]] += 1
    return freq, tags


def syllabic_l_candidate(ph):
    """Dictionary signature of a word-final syllabic /l/."""
    if len(ph) < 3 or bare(ph[-1]) != "L":
        return False
    prev = bare(ph[-2])
    # AH0 L is the canonical form; a consonant + L (bottle -> B AA1 T AH0 L in
    # most entries, but some ship T L) is the same sound.
    if prev == "AH" and ph[-2].endswith("0"):
        return True
    if prev not in VOWELS:
        return True
    return False


FINAL_CARRIER = [
    "The crew spent the rest of that evening discussing the {W}.",
    "Nobody at the office could account for the sudden {W}.",
    "By the time the shift ended they had finished the {W}.",
    "What reached the station that night was an unusually clear {W}.",
]


def all_phones(a):
    """Group common words by the phone the FE ends them on, and emit a probe
    corpus that exercises every one of them PHRASE-FINALLY."""
    import json
    stock = load_stock(a.stock)
    freq, tags = brown_freq(a.brown)
    words = [w for _f, w in
             sorted(((f, w) for w, f in freq.items()
                     if WORD_RE.match(w) and 3 <= len(w) <= 14 and w in stock),
                    reverse=True)][:a.probe]
    print(f"probing the {len(words)} most frequent dictionary words through "
          f"the {a.voice} FE, phrase-finally ...")
    by = defaultdict(list)
    for i in range(0, len(words), 120):
        chunk = words[i:i + 120]
        texts = [FINAL_CARRIER[j % len(FINAL_CARRIER)].replace("{W}", w)
                 for j, w in enumerate(chunk, start=i)]
        bodies = vb_fe.synth_bodies(texts, L.VOICES[a.voice], a.voice)
        for w, t, body in zip(chunk, texts, bodies):
            got = vb_fe.parse_word_prons(body)
            names = [x.lower() for x, _p in got]
            # ⚠ THE WORD MUST STILL BE LAST. A frame whose target drifted off
            # the end is a medial example wearing a phrase-final label.
            if not names or names[-1] != w:
                continue
            phs = [ph for _st, ph in dict((x.lower(), p) for x, p in got)[w]]
            if phs:
                by[phs[-1]].append((w, t))
        print(f"  {sum(len(v) for v in by.values()):,} usable of "
              f"{i + len(chunk):,}", flush=True)

    print(f"\n{len(by)} distinct word-final phones:")
    for ph in sorted(by, key=lambda k: -len(by[k])):
        print(f"    {ph:<5s} {len(by[ph]):>4d} words   "
              f"e.g. {' '.join(w for w, _t in by[ph][:5])}")

    if a.write:
        per = max(1, a.per_word)
        lines, wl = [], {}
        for ph in sorted(by):
            rows = by[ph][:per]
            wl[ph] = [w for w, _t in by[ph]]
            lines.extend(t for _w, t in rows)
        p = DATA / "vb_final_probe.txt"
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        q = DATA / "vb_final_words.json"
        q.write_text(json.dumps(wl, indent=1), encoding="utf-8")

        # A POS-tagged list of every one of them, so vb_phrasegen --final can
        # generate over ALL word-final phones rather than one at a time. The
        # phrase-final hole is not el-specific: 17 of 22 phones measure below
        # 0.70 of jill's extent in that position (vb_gapaudit).
        # ⭐ ORDER BY MEASURED NEED, WORST FIRST. vb_phrasegen's budget cut is
        # a round-robin in list order, so whatever leads this file survives a
        # tight budget. Ordering alphabetically once dropped `church`, `each`,
        # `much` and `touch` while `ch` was the 3rd-worst cell in the audit.
        # Ranking is the phrase-final duration ratio from
        #   vb_gapaudit.py --texts data/vb_final_probe.txt
        # RE-DERIVE IT if the corpus changes; it is a measurement, not a
        # constant.
        rank = {p: i for i, p in enumerate(a.order.split(","))}
        secs = defaultdict(list)
        for ph in sorted(wl, key=lambda p: (rank.get(p, 999), p)):
            for w in wl[ph]:
                t = tags.get(w, Counter()).most_common(1)
                secs[TAGMAP.get(t[0][0] if t else "NN", "NOUN")].append(w)
        out = ["# Common words grouped by the phone the FE ENDS them on.",
               "#",
               "# For the PHRASE-FINAL coverage hole. Medial coverage is fine",
               "# (ratios 0.95-1.09 vs jill); phrase-finally 17 of 22 phones",
               "# are below 0.70, worst z 0.41 / p 0.44 / ch 0.46 / s 0.49.",
               "#",
               "# ⚠ Generate these with vb_phrasegen --final, never with the",
               "# default frames -- the mid-sentence rule would fill the",
               "# position that is already healthy.",
               "#",
               "# per final phone: "
               + "  ".join(f"{k}:{len(v)}" for k, v in
                           sorted(wl.items(), key=lambda z: -len(z[1]))),
               ""]
        for sec in ("NOUN", "NOUNS", "ADJ", "VERB", "ADV"):
            ws = secs.get(sec)
            if not ws:
                continue
            out.append(f"[{sec}]")
            for i in range(0, len(ws), 8):
                out.append(" ".join(ws[i:i + 8]))
            out.append("")
        r = DATA / "vb_final_wordlist.txt"
        r.write_text("\n".join(out), encoding="utf-8")
        print(f"-> {r}  ({sum(len(v) for v in secs.values())} words, "
              f"POS-tagged, all final phones)")
        print(f"\n-> {p}  ({len(lines)} sentences, "
              f"{per} per final phone)")
        print(f"-> {q}  (word lists per final phone)")
        print("   next: vb_gapaudit.py --texts "
              f"{p} --n {len(lines)}")
    else:
        print("\nreport only -- re-run with --write")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", default="jill",
                    help="the voice whose FE decides, and which will RENDER "
                         "the material for conversion")
    ap.add_argument("--stock", default=STOCK)
    ap.add_argument("--brown", default=BROWN)
    ap.add_argument("--probe", type=int, default=400,
                    help="how many top-frequency candidates to send to the FE")
    ap.add_argument("--min-freq", type=int, default=2)
    ap.add_argument("--per-word", type=int, default=12,
                    help="with --all-phones: probe sentences per final phone")
    ap.add_argument("--order",
                    default="z,p,ch,s,k,ay,ey,f,jh,er,v,d,n,m,el,uw,t,iy,"
                            "ng,l,th,ow,sh,ao,aw,en,b,g,oy,ah,ax,r",
                    help="final phones worst-first, from vb_gapaudit's "
                         "phrase-final duration ratio. Leads the emitted word "
                         "list so a tight --budget-mb keeps the scarce cells.")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--out", default=str(DATA / "vb_el_wordlist.txt"))
    ap.add_argument("--all-phones", action="store_true",
                    help="ignore the syllabic-l filter: probe the most common "
                         "words outright and GROUP them by whatever phone the "
                         "FE actually ends them on. Produces a probe corpus "
                         "that puts every word-final phone in phrase-final "
                         "position, which is the only way to audit that "
                         "position -- the weather corpus carries one "
                         "phrase-final phone per line.")
    a = ap.parse_args()

    if a.all_phones:
        return all_phones(a)

    stock = load_stock(a.stock)
    print(f"stock dictionary: {len(stock):,} words")
    ours = load_stock(OURS) if OURS.is_file() else {}
    print(f"our corpus vocabulary: {len(ours):,} words")

    cand = [w for w, ph in stock.items()
            if WORD_RE.match(w) and 4 <= len(w) <= 14
            and syllabic_l_candidate(ph)]
    print(f"dictionary candidates ending in a syllabic /l/: {len(cand):,}")

    freq, tags = brown_freq(a.brown)
    print(f"brown frequency table: {len(freq):,} word types")
    scored = sorted(((freq.get(w, 0), w) for w in cand), reverse=True)
    usable = [(f, w) for f, w in scored if f >= a.min_freq]
    print(f"  with brown frequency >= {a.min_freq}: {len(usable):,}")

    have = [(f, w) for f, w in usable if w in ours]
    lack = [(f, w) for f, w in usable if w not in ours]
    print(f"  already in OUR corpus: {len(have):,}   absent: {len(lack):,}")
    if a.report:
        print("\n  syllabic-l words WE ALREADY HAVE (these are the pool "
              "'international' is drawing on):")
        for f, w in have[:40]:
            print(f"    {w:<18s} brown {f:>5d}")
        print(f"\n  top absent candidates by frequency:")
        for f, w in lack[:40]:
            print(f"    {w:<18s} brown {f:>5d}")
        return 0

    # ⚠ FE-VERIFY. Probe mid-sentence, because that is where the generated
    # corpus will place them and because a phrase-final probe changes the
    # reduction the FE applies.
    want = [w for _f, w in lack[:a.probe]]
    print(f"\nprobing {len(want)} words through the {a.voice} FE ...")
    kept, rejected = [], []
    for i in range(0, len(want), 120):
        chunk = want[i:i + 120]
        texts = [f"The {w} report was issued earlier this evening." for w in chunk]
        bodies = vb_fe.synth_bodies(texts, L.VOICES[a.voice], a.voice)
        for w, body in zip(chunk, bodies):
            prons = dict((x.lower(), p) for x, p in
                         vb_fe.parse_word_prons(body))
            p = prons.get(w)
            if not p:
                rejected.append((w, "FE never said it"))
                continue
            phs = [ph for _st, ph in p]
            if phs and phs[-1] == "el":
                kept.append(w)
            else:
                rejected.append((w, " ".join(phs[-3:])))
        print(f"  {len(kept):,} kept of {i + len(chunk):,} probed", flush=True)

    print(f"\n⭐ {len(kept):,} words END IN `el` ACCORDING TO THE FE "
          f"({len(rejected):,} rejected)")
    why = Counter(r for _w, r in rejected)
    print("  what the rejects ended in instead:")
    for k, v in why.most_common(8):
        print(f"    {k:<24s} {v:>4d}")

    if a.write:
        secs = defaultdict(list)
        for w in kept:
            t = tags.get(w, Counter()).most_common(1)
            sec = TAGMAP.get(t[0][0] if t else "NN", "NOUN")
            secs[sec].append(w)
        lines = [
            "# Words the FE pronounces with a WORD-FINAL SYLLABIC /l/.",
            "#",
            "# For the 'international' -> 'internation-' defect: her final",
            "# syllabic /l/ is 60 ms against jill's 217, from a pool of 2. The",
            "# engine plays segmentation verbatim, so no cost, weight or gate",
            "# can lengthen it -- only owning a longer unit can.",
            "#",
            "# ⚠ EVERY WORD HERE WAS PROBED THROUGH THE FE, not looked up. The",
            "# `ax l` -> `el` reduction happens during synthesis, so the",
            f"# dictionary cannot predict it. {len(kept)} of "
            f"{len(kept) + len(rejected)} candidates survived.",
            "#",
            "# ⚠ Aim at CONTEXT, not at the phone. The 24,341-unit broad",
            "# gap-fill took WER 14.3% -> 19.0% by filling nothing and",
            "# displacing real audio (project_rvc_gapfill_negative).",
            "",
        ]
        for sec in ("NOUN", "NOUNS", "ADJ", "VERB", "ADV"):
            ws = secs.get(sec)
            if not ws:
                continue
            lines.append(f"[{sec}]")
            for i in range(0, len(ws), 8):
                lines.append(" ".join(ws[i:i + 8]))
            lines.append("")
        open(a.out, "w", encoding="utf-8").write("\n".join(lines))
        print(f"\n-> {a.out}")
        print("   next: vb_phrasegen.py --words "
              f"{a.out} --per-word 6 --write")
    else:
        print("\nreport only -- re-run with --write")
    return 0


if __name__ == "__main__":
    sys.exit(main())
