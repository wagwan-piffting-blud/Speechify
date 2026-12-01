#!/usr/bin/env python3
"""Carrier sentences that teach a weather voice the place names it never said.

A concatenative voice can only offer a WHOLE WORD it has a recording of. Tom's
real corpus is 829 distinct words of zone-forecast boilerplate, so most US city
and county names are absent entirely -- not cut away, never recorded. No
keep-list recovers those; only new material does.

⭐ THE CARRIER IS AN NWS COUNTY LIST, ON PURPOSE. Bulletins really do read
"...for the following counties: Clay, Clinch, Coffey and Pierce", so the names
land in the prosodic position they will be requested in, with clean word
boundaries either side. Names dropped into unrelated prose would be aligned in
a context the engine never asks for.

⛔ THE GATE THIS TOOL EXISTS FOR. ST2 renders from espeak IPA, but the units
are LABELLED from spfy's own front end via the MFA dictionary. Where those two
disagree on a name, the audio says one thing and the label claims another --
[[project_wrong_text_hides_behind_selfconsistent_textgrid]] at phone level,
and it will pass every alignment check because both halves are self-consistent.
So each name is phonemized BOTH ways and one that disagrees beyond `--max-dist`
is reported and dropped rather than rendered.

    py vb_placelines.py --words place_missing_words.txt --out lines.txt

SPDX-License-Identifier: GPL-3.0-or-later
"""
import argparse
import os
import re
import sys
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import vb_fe  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    except (AttributeError, ValueError):
        pass

# espeak -> ARPA-ish buckets, coarse on purpose. The comparison is "did the two
# front ends hear the same WORD", not "are these the same allophone", and a
# fine-grained mapping would reject names over differences nobody can hear.
IPA_CLASS = {
    "ɑ": "A", "æ": "A", "ʌ": "A", "ə": "A", "ɐ": "A", "ɒ": "A", "a": "A",
    "ɛ": "E", "e": "E", "ɪ": "I", "i": "I", "ɔ": "O", "o": "O", "ʊ": "U",
    "u": "U", "ɜ": "R", "ɚ": "R", "ɝ": "R",
    "p": "P", "b": "B", "t": "T", "d": "D", "k": "K", "g": "G", "ɡ": "G",
    "f": "F", "v": "V", "θ": "TH", "ð": "TH", "s": "S", "z": "Z",
    "ʃ": "SH", "ʒ": "SH", "h": "H", "m": "M", "n": "N", "ŋ": "NG",
    "l": "L", "ɹ": "R", "r": "R", "j": "Y", "w": "W", "tʃ": "CH", "dʒ": "JH",
}
ARPA_CLASS = {
    "AA": "A", "AE": "A", "AH": "A", "AO": "O", "AW": "A", "AY": "A",
    "EH": "E", "ER": "R", "EY": "E", "IH": "I", "IY": "I", "OW": "O",
    "OY": "O", "UH": "U", "UW": "U", "AX": "A", "IX": "I",
    "B": "B", "CH": "CH", "D": "D", "DH": "TH", "DX": "T", "F": "F",
    "G": "G", "HH": "H", "H": "H", "JH": "JH", "K": "K", "L": "L",
    "EL": "L", "M": "M", "N": "N", "EN": "N", "NG": "NG", "P": "P",
    "R": "R", "S": "S", "SH": "SH", "T": "T", "TH": "TH", "V": "V",
    "W": "W", "Y": "Y", "Z": "Z", "ZH": "SH",
}


def ipa_skeleton(s):
    out, i = [], 0
    s = re.sub(r"[ˈˌː\s\.\-]", "", s)
    while i < len(s):
        two = s[i:i + 2]
        if two in IPA_CLASS:
            out.append(IPA_CLASS[two])
            i += 2
            continue
        out.append(IPA_CLASS.get(s[i], ""))
        i += 1
    return [c for c in out if c]


def arpa_skeleton(phones):
    out = []
    for p in phones:
        p = re.sub(r"\d", "", str(p)).upper()
        c = ARPA_CLASS.get(p)
        if c:
            out.append(c)
    return out


def edit(a, b):
    if not a or not b:
        return max(len(a), len(b))
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1,
                           prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--words", required=True,
                    help="one place NAME per line (not FE words)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--per-line", type=int, default=5,
                    help="names per carrier sentence")
    ap.add_argument("--repeats", type=int, default=2,
                    help="how many carriers each name appears in; a single "
                         "anchor is one bad alignment away from none")
    ap.add_argument("--max-dist", type=float, default=0.34,
                    help="reject a name whose espeak and FE pronunciations "
                         "differ by more than this fraction of its length")
    ap.add_argument("--vcf", default=r"/home/wags/Documents/Speechify"
                                     r"/en-US/tom/tom.vcf")
    ap.add_argument("--no-gate", action="store_true",
                    help="skip the pronunciation-agreement gate (don't)")
    ap.add_argument("--drop-names", default=None,
                    help="file of names to exclude -- for ones the GATE "
                         "passes but the model still mispronounces. The gate "
                         "proves the two front ends AGREE on a name; it "
                         "cannot prove ST2 rendered it that way, and only an "
                         "ear catches the difference.")
    a = ap.parse_args()

    names = [l.strip() for l in
             Path(a.words).read_text(encoding="utf-8").splitlines()
             if l.strip() and not l.startswith("#")]
    names = list(dict.fromkeys(names))
    print(f"{len(names)} name(s) in")

    if a.drop_names:
        bad = {l.strip().lower() for l in
               Path(a.drop_names).read_text(encoding="utf-8").splitlines()
               if l.strip() and not l.startswith("#")}
        before = len(names)
        names = [n for n in names if n.strip().lower() not in bad]
        print(f"  --drop-names: removed {before - len(names)} "
              f"of {len(bad)} listed")

    keep = names
    if not a.no_gate:
        try:
            import phonemizer
            backend = phonemizer.backend.EspeakBackend(
                language="en-us", preserve_punctuation=False,
                with_stress=False)
        except Exception as exc:
            print(f"⛔ espeak unavailable ({type(exc).__name__}: {exc}); "
                  f"cannot run the agreement gate. Re-run with --no-gate only "
                  f"if you accept mislabelled units.", file=sys.stderr)
            return 2
        ipa = backend.phonemize(names)
        prons = vb_fe.word_prons(names, vcf=a.vcf)
        keep, drop = [], []
        for name, ip, pr in zip(names, ipa, prons):
            fe_phones = [ph for _w, seq in (pr or []) for _st, ph in seq]
            s_ipa, s_fe = ipa_skeleton(ip), arpa_skeleton(fe_phones)
            d = edit(s_ipa, s_fe)
            norm = d / max(len(s_ipa), len(s_fe), 1)
            (keep if norm <= a.max_dist else drop).append((name, norm))
        print(f"  agreement gate: {len(keep)} kept, {len(drop)} dropped "
              f"(> {a.max_dist:.2f} normalised edit distance)")
        for name, d in sorted(drop, key=lambda x: -x[1])[:12]:
            print(f"    drop {name!r}  d={d:.2f}")
        keep = [n for n, _d in keep]

    pool = []
    for _ in range(a.repeats):
        pool.extend(keep)
    lines, i = [], 0
    # ⛔ THE LIST IS ITS OWN SENTENCE AND "End." TAKES THE TERMINAL RELEASE.
    # With the carrier written as "...include Watonwan, Waukesha and Webb."
    # ST2 gave the LAST name a breathy sentence-final release that reads as a
    # trailing /s/ -- "Webbs". The label says `webb`, so the unit would be
    # audio-says-one-thing / label-says-another, which every alignment check
    # passes because both halves are self-consistent
    # ([[project_wrong_text_hides_behind_selfconsistent_textgrid]]).
    #
    # Trailing "End." is how NWS bulletins actually terminate a list, and it
    # moves the phrase-final position onto a word we do not need an anchor for.
    templates = [
        "The National Weather Service has issued a severe thunderstorm "
        "warning for the following counties. {}. End.",
        "This watch includes the following areas. {}. End.",
        "Locations impacted include. {}. End.",
        "A flood advisory remains in effect for the following. {}. End.",
        "Affected communities include. {}. End.",
    ]
    while i < len(pool):
        grp = pool[i:i + a.per_line]
        i += a.per_line
        if len(grp) > 1:
            body = ", ".join(grp[:-1]) + " and " + grp[-1]
        else:
            body = grp[0]
        lines.append(templates[len(lines) % len(templates)].format(body))

    out = Path(a.out)
    out.write_text("".join(f"place_{n:05d}|{t}\n"
                           for n, t in enumerate(lines)), encoding="utf-8")
    words = sum(len(t.split()) for t in lines)
    print(f"  {len(lines)} carrier line(s), {words:,} words "
          f"(~{words / 2.9 / 60:.0f} min of speech at 2.9 w/s)")
    print(f"  wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
