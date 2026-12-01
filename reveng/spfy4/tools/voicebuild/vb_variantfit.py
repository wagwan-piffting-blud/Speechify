#!/usr/bin/env python3
"""Let the AUDIO choose the pronunciation, for every suspect word at once.

THE PROBLEM THIS GENERALISES. `alki` was found by ear and then confirmed by
hand. That does not scale, and every check that might scale is circular or
blind: `vb_dict` builds MFA's dictionary FROM the FE, so aligner and table
agree on whatever the FE said; `english_us_arpa.dict` contains the FE's own
wrong `alki AE1 L K IY0`; the gazetteer has never heard of Alki Point; and
`vb_acoustaudit.py` can confirm a suspected word but cannot enumerate -- 0 of
24 rare words clear Bonferroni once ~72 chance flags are accounted for.

WHAT BREAKS THE CIRCLE. Give MFA a CHOICE. A dictionary may hold several
pronunciations per word, and the aligner picks the one the acoustics prefer --
a likelihood ratio between complete pronunciations under a context-dependent
HMM, not one unit against a 6-D Gaussian. Offer `ae l k iy` AND `ae l k ay`
and the recording arbitrates. Nothing about that consults the FE twice.

⚠⚠ THE WHOLE THING RESTS ON ONE CONTROL. If MFA drifts off a pronunciation
that is already CORRECT whenever alternatives are offered, then a non-FE
result means nothing. So known-good common words get variants too, and the
fraction where MFA keeps the FE pron IS the specificity. Read that number
before reading any finding. Two positive controls run beside it:

    alki    the FE says `iy`; the ear, and F1 978 Hz, say `ay`
    cloudy  the dictionary says DX; the ear says the DH variant
            (project_mara_cloudy_rule, decided before this tool existed)

⚠ Variants are written with the SAME probability columns as the entry they
came from. The trained dictionary carries learned pronunciation probabilities,
and leaving the FE's entry with its own value would hand it a prior the
alternatives do not get -- the test would then measure the prior.

    python vb_variantfit.py --prepare      # write the dictionary
    python vb_variantfit.py --report       # read the alignment back
"""
import argparse
import os
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)
from vb_slotsrc import tg_tiers

DICT_IN = r"/home/wags/ctmp/swi_plus_ix.dict"
DICT_OUT = r"/home/wags/ctmp/swi_variants.dict"
TG = r"/home/wags/ctmp/donnast2_tg8_swi_var"
TARGETS = r"/home/wags/ctmp/gate_rare.txt"

# The swi phone set's vowels, as the trained model spells them.
VOWELS = ["AA", "AE", "AH", "AO", "AW", "AY", "EH", "ER", "EY", "IH", "IY",
          "OW", "OY", "UH", "UW", "AX", "IX"]
# ⚠ Substituting EVERY vowel everywhere makes a word with 3 vowels carry 48
# entries, and the aligner's freedom to explain away bad audio grows with it.
# Confusability is not the criterion either -- the alki error is iy/ay, which
# are far apart. What matters is that the set is FIXED and applied identically
# to controls and targets, so the drift it causes is measured, not assumed.
CONTROLS = ("temperature humidity pressure sunny cloudy northwest degrees "
            "inches rising falling thunderstorm tonight morning afternoon "
            "showers scattered visibility barometer forecast weather county "
            "warning watch advisory expected winds gusting overnight").split()
# ⚠⚠ THE COMMON-WORD CONTROL ABOVE IS NOT THE RIGHT NULL, and reading it as
# one produced a false result the first time this ran. Controls averaged
# hundreds of tokens and targets one or two, so 99.5% vs 84% measured RARITY,
# not pronunciation -- a rare word sits at a phrase edge with less context and
# the aligner is freer to pick oddly, which is why targets "moved" to things
# like `november -> N OW2 V AY1 M B ER0`.
#
# The matched null is a word that is equally RARE and whose FE pronunciation
# is not in doubt: ordinary English, in the lowercase `words` corpus or tagged
# non-proper anywhere in Brown. Both arms then differ in one thing only.
# See feedback_filter_both_arms_identically.
MATCHED_MAX_OCC = 2
STRESS = re.compile(r"^([A-Z]+)(\d?)$")


def parse_dict(path):
    """-> {word: [(cols, [phones]), ...]} preserving the probability columns."""
    out = defaultdict(list)
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            p = line.rstrip("\n").split("\t")
            if len(p) < 2:
                p = line.split()
                if len(p) < 2:
                    continue
                w, rest = p[0], p[1:]
                cols = []
            else:
                w = p[0]
                rest = p[-1].split()
                cols = p[1:-1]
            out[w.lower()].append((cols, rest))
    return out


def variants(phones):
    """Every single-vowel substitution of `phones`, stress preserved."""
    out = []
    for i, ph in enumerate(phones):
        m = STRESS.match(ph)
        if not m or m.group(1) not in VOWELS:
            continue
        base, st = m.group(1), m.group(2)
        for v in VOWELS:
            if v == base:
                continue
            alt = list(phones)
            alt[i] = v + st
            out.append(alt)
    return out


def word_counts():
    """word -> occurrences, from the .lab files the aligner reads."""
    lab = (r"/home/wags/Documents/Speechify/reveng/en-US/donnast2"
           r"/output/audio")
    c = Counter()
    for fn in os.listdir(lab):
        if fn.endswith(".lab"):
            with open(os.path.join(lab, fn), encoding="utf-8",
                      errors="replace") as f:
                c.update(f.read().lower().split())
    return c


def matched_controls(d, targets):
    """Rare words whose FE pronunciation is NOT in doubt -- the real null."""
    import nltk
    nltk.data.path.insert(0, r"/home/wags/nltk_data")
    from nltk.corpus import brown, words as nltk_words
    ordinary = {w for w in nltk_words.words() if w.islower()}
    ordinary |= {w.lower() for w, t in brown.tagged_words()
                 if not t.startswith("NP")}
    wc = word_counts()
    return {w for w in d
            if w in ordinary and w not in targets
            and 1 <= wc.get(w, 0) <= MATCHED_MAX_OCC}, wc


def prepare(a):
    d = parse_dict(DICT_IN)
    print(f"base dictionary: {len(d):,} words")
    tw = set()
    if os.path.exists(a.targets):
        with open(a.targets, encoding="utf-8") as f:
            tw = {ln.strip().lower() for ln in f
                  if ln.strip() and not ln.startswith("#")}
    tw |= {"alki"}
    ctl = {c for c in CONTROLS if c in d}
    mctl, wc = matched_controls(d, tw)
    with open(r"/home/wags/ctmp/variant_matched_controls.txt", "w",
              encoding="utf-8", newline="\n") as fh:
        for w in sorted(mctl):
            fh.write(w + "\n")
    both = (tw | ctl | mctl) & set(d)
    tmed = sorted(wc.get(w, 0) for w in tw & set(d))
    cmed = sorted(wc.get(w, 0) for w in mctl)
    print(f"  targets present {len(tw & set(d)):,} of {len(tw):,}   "
          f"common controls {len(ctl)}   MATCHED controls {len(mctl)}")
    print(f"  occurrences -- targets median "
          f"{tmed[len(tmed)//2] if tmed else 0}, matched controls median "
          f"{cmed[len(cmed)//2] if cmed else 0}  (these must agree)")

    n_ent = 0
    with open(DICT_OUT, "w", encoding="utf-8", newline="\n") as fh:
        for w in sorted(d):
            seen = set()
            for cols, ph in d[w]:
                rows = [ph]
                if w in both:
                    rows += variants(ph)
                for r in rows:
                    k = " ".join(r)
                    if k in seen:
                        continue
                    seen.add(k)
                    # ⚠ identical columns for every variant of a word: the
                    # learned probability on the original entry would
                    # otherwise be a prior the alternatives never get.
                    fh.write(w + ("\t" + "\t".join(cols) if cols else "")
                             + "\t" + k + "\n")
                    n_ent += 1
    print(f"  wrote {DICT_OUT}: {n_ent:,} entries "
          f"({n_ent - sum(len(v) for v in d.values()):,} added)")
    print(f"\n  now align, then --report:")
    print(f"    mfa align /home/wags/ctmp/swi_mfa_corpus2 {DICT_OUT} "
          f"/home/wags/ctmp/swi_plus_ix_model.zip {TG} --clean -j 20")


def report(a):
    d = parse_dict(DICT_IN)
    fe = {w: " ".join(v[0][1]) for w, v in d.items() if v}
    tw = set()
    if os.path.exists(a.targets):
        with open(a.targets, encoding="utf-8") as f:
            tw = {ln.strip().lower() for ln in f
                  if ln.strip() and not ln.startswith("#")}
    tw |= {"alki"}
    ctl = {c for c in CONTROLS if c in d}
    mctl = set()
    if os.path.exists(r"/home/wags/ctmp/variant_matched_controls.txt"):
        with open(r"/home/wags/ctmp/variant_matched_controls.txt",
                  encoding="utf-8") as f:
            mctl = {ln.strip() for ln in f if ln.strip()}
    want = tw | ctl | mctl

    chosen = defaultdict(Counter)
    n_tok = 0
    for root, _dirs, files in os.walk(a.tg):
        for fn in files:
            if not fn.endswith(".TextGrid"):
                continue
            t = tg_tiers(Path(root) / fn)
            if not t:
                continue
            ph = [(x, y, s.strip()) for x, y, s in t.get("phones", [])
                  if s.strip() and s.strip() not in ("sil", "sp", "spn", "")]
            for wx, wy, ws in t.get("words", []):
                w = ws.strip().lower()
                if w not in want:
                    continue
                got = [s for x, y, s in ph if x >= wx - 1e-6 and y <= wy + 1e-6]
                if got:
                    chosen[w][" ".join(got)] += 1
                    n_tok += 1
    print(f"{n_tok:,} tokens read from {a.tg}")

    def rate(words):
        keep = tot = 0
        for w in words:
            if w not in chosen:
                continue
            for pron, c in chosen[w].items():
                tot += c
                if pron == fe.get(w):
                    keep += c
        return keep, tot

    if mctl:
        mk, mt = rate(mctl)
        tk0, tt0 = rate(tw)
        print(f"\n  ⭐⭐ MATCHED CONTROL -- {len(mctl)} equally RARE words "
              f"whose FE pronunciation is not in doubt:")
        print(f"     kept the FE pron on {mk:,} of {mt:,} tokens "
              f"= {100.0*mk/max(mt,1):.1f}%")
        print(f"     targets kept it on {100.0*tk0/max(tt0,1):.1f}% "
              f"({tt0:,} tokens)")
        d_t = 100.0 * (1 - tk0 / max(tt0, 1))
        d_c = 100.0 * (1 - mk / max(mt, 1))
        print(f"     movement: targets {d_t:.1f}% vs matched control "
              f"{d_c:.1f}%  ->  EXCESS {d_t - d_c:+.1f} points")
        try:
            from scipy.stats import fisher_exact
            odds, p = fisher_exact([[tt0 - tk0, tk0], [mt - mk, mk]])
            # ⚠ Report the SIZE beside the p. A null is not a clean bill of
            # health -- it can equally mean the test had no power, and here
            # the positive control says exactly that.
            print(f"     Fisher exact p={p:.3f}, odds ratio {odds:.2f}")
        except ImportError:
            pass
        if abs(d_t - d_c) < 5.0:
            print(f"     ⛔ the arms move together, so target movement is "
                  f"RARITY, not pronunciation. Nothing below is a finding.")
            print(f"     ⛔ and note the POSITIVE control below: if alki is "
                  f"not recovered, this is a test WITHOUT POWER, not "
                  f"evidence that the FE is right.")

    ck, ct = rate(ctl)
    print(f"\n  ⚠ common-word control -- {len(ctl)} words, hundreds of tokens "
          f"each. NOT the null for a rare word; kept here only to show the\n"
          f"    aligner is stable when it has plenty of context:")
    print(f"     MFA kept the FE pronunciation on {ck:,} of {ct:,} tokens "
          f"= {100.0*ck/max(ct,1):.1f}% specificity")
    if ct and ck / ct < 0.90:
        print(f"     ⛔ BELOW 90%: the aligner drifts off pronunciations that "
              f"are already right, so a non-FE result on a target means "
              f"nothing. Do not read the findings below.")
    print(f"     per-control drift, worst 6:")
    rows = []
    for w in sorted(ctl):
        if w not in chosen:
            continue
        tot = sum(chosen[w].values())
        keep = chosen[w].get(fe.get(w, ""), 0)
        rows.append(((tot - keep) / max(tot, 1), w, tot - keep, tot))
    for r, w, bad, tot in sorted(rows, reverse=True)[:6]:
        top = chosen[w].most_common(1)[0]
        print(f"       {100*r:5.1f}%  {bad:>4}/{tot:<5} {w:<14} "
              f"FE[{fe.get(w,'?')}]  most-picked[{top[0]}] x{top[1]}")

    print(f"\n  ⭐ POSITIVE CONTROLS -- answers known before this tool ran:")
    for w, why in (("alki", "ear + F1 978 Hz say /ay/, FE says /iy/"),
                   ("cloudy", "ear says the DH variant, dict says DX")):
        if w not in chosen:
            print(f"     {w:<8} no tokens")
            continue
        for pron, c in chosen[w].most_common(4):
            tag = "  <- FE" if pron == fe.get(w) else ""
            print(f"     {w:<8} x{c}  {pron}{tag}")
        print(f"              ({why})")

    tk, tt = rate(tw)
    print(f"\n  TARGETS -- {len([w for w in tw if w in chosen])} present, "
          f"{tt:,} tokens, MFA kept the FE pron on "
          f"{100.0*tk/max(tt,1):.1f}%")
    print(f"  words where the audio prefers something else "
          f"(non-FE share, FE -> picked):")
    rows = []
    for w in sorted(tw):
        if w not in chosen or w in ctl:
            continue
        tot = sum(chosen[w].values())
        keep = chosen[w].get(fe.get(w, ""), 0)
        if keep == tot:
            continue
        rows.append(((tot - keep) / max(tot, 1), tot - keep, tot, w))
    for r, bad, tot, w in sorted(rows, reverse=True)[:a.report]:
        top = [p for p, _c in chosen[w].most_common() if p != fe.get(w)][:1]
        print(f"    {100*r:5.1f}%  {bad:>3}/{tot:<3} {w:<16} "
              f"FE[{fe.get(w,'?')}]")
        if top:
            print(f"           {'':<21} -> [{top[0]}]")
    print(f"\n  {len(rows)} of {len([w for w in tw if w in chosen])} targets "
          f"moved. ⚠ compare that share against the control drift above; "
          f"only the EXCESS is signal.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--prepare", action="store_true")
    ap.add_argument("--targets", default=TARGETS)
    ap.add_argument("--tg", default=TG)
    ap.add_argument("--report-n", dest="report", type=int, default=30)
    a = ap.parse_args()
    if a.prepare:
        prepare(a)
    else:
        report(a)


if __name__ == "__main__":
    main()
