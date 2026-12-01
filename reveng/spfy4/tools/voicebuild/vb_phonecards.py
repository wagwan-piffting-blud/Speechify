#!/usr/bin/env python3
"""Build the review deck for phone surgery: suspect word -> audio + context.

The front end is `vb_phonefix.py`. This is the slow half, kept separate for the
same reason `wb_review_build.py` is: scanning every TextGrid once and cutting
clips takes seconds, and the reviewer should never wait on it mid-session.

Cards come from two independent detectors, because they fail differently:

  VOCAB    words absent from the CRS corpus, jill's recorded vocabulary and
           the trusted-text routes. Catches inventions like `tithe` for TIDE.
  UNALIGNED words present in the .txt but ABSENT from the aligned word tier.
           MFA could not place them at all, so both the label AND the
           boundaries around them are unreliable. `tithed` scored 96 in the
           text and 0 in the tier -- a stronger signal than rarity, and one
           the vocabulary audit alone would have ranked far lower.

⚠ RARE IS NOT WRONG. Weather text is full of place names. This deck RANKS; the
audio decides.

    python vb_phonecards.py --per-word 6
"""
import argparse
import json
import os
import re
import sys
import wave
from collections import Counter, defaultdict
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
TG = OUT / "audio_tg"
DECK = DATA / "vb_phonecards"
CARDS = DECK / "cards.json"

_IVAL = re.compile(r"intervals \[\d+\]:\s*xmin = ([\d.]+)\s*xmax = ([\d.]+)\s*"
                   r'text = "([^"]*)"')
_W = re.compile(r"[a-z']+")


def words(s):
    return _W.findall(s.lower())


def word_tier(path):
    txt = path.read_text(encoding="utf-8", errors="replace")
    cut = txt.find('name = "words"')
    if cut < 0:
        return []
    end = txt.find('name = "phones"', cut)
    seg = txt[cut:end if end > 0 else len(txt)]
    return [(float(a), float(b), w) for a, b, w in _IVAL.findall(seg)]


def lab_tokens(p):
    return _W.findall(p.read_text(encoding="utf-8", errors="replace").lower())


def occurrence_cards(tokens, per_token, pad, max_resid=1.5, max_span=3.0):
    """One card per OCCURRENCE, for tokens the FE expands a fixed way.

    `mph` always becomes "miles per hour", but she says "an" about as often --
    so the choice is per utterance and a global rule is wrong by construction.
    Same for `st` (saint / ess tea) and the ordinal-vs-cardinal numbers.

    Finding the audio takes two hops, because the aligner never saw the
    acronym: align the raw .txt against the .lab to learn WHICH spoken words
    the token became, then take those words' intervals from the tier. The
    tier's non-empty word intervals are 1:1 with the .lab tokens, in order.
    """
    from difflib import SequenceMatcher
    import vb_extentcheck as EX
    src = ORIG if ORIG.is_dir() else AUDIO
    cards = []
    seen = Counter()
    n_displaced = 0
    displaced_rec = Counter()
    capped = Counter()
    # What each token is known to become, from the corpus-wide expansion
    # survey. This is what turns a coarse alignment window into an exact hit.
    expect = defaultdict(list)
    ep = DATA / "vb_expansions.json"
    if ep.is_file():
        for x in json.loads(ep.read_text(encoding="utf-8"))["expansions"]:
            if x["text"] in tokens:
                expect[x["text"]].append(x["spoken"])
    # ⚠ THE DISCOVERY FILE MISSES EXACTLY THE TOKENS THAT MATTER MOST.
    # `vb_expansions.py` drops any opcode covering more than two text tokens,
    # and `mph` almost always sits inside a long number-expansion block, so it
    # never appears there -- and locating by discovered phrase alone produced
    # ZERO mph cards. These are measured directly from the front end
    # (see the FE probe: 'WINDS 10 MPH' -> "winds ten miles per hour"), not
    # guessed.
    MEASURED = {
        "mph": ["miles per hour"],
        "kt": ["keigh tea"],
    }
    for w, v in MEASURED.items():
        if w in tokens:
            for phrase in v:
                if phrase not in expect[w]:
                    expect[w].append(phrase)
    for w in tokens:
        expect[w].append(w)          # a token may pass through unchanged
        expect[w].sort(key=lambda s: -len(s.split()))
    for tp in sorted(src.glob("*.txt")):
        if tp.stem.startswith("rvc_"):
            continue
        lp = AUDIO / f"{tp.stem}.lab"
        tg = TG / f"{tp.stem}.TextGrid"
        if not (lp.is_file() and tg.is_file()):
            continue
        t = _W.findall(tp.read_text(encoding="utf-8",
                                    errors="replace").lower())
        l = lab_tokens(lp)
        if not t or not l:
            continue
        tier = [(s, e, w) for s, e, w in word_tier(tg) if w.strip()]
        if len(tier) != len(l):
            # The tier and the lab must line up token for token or the hop
            # below lands on the wrong words; skip rather than guess.
            continue
        sm = SequenceMatcher(a=t, b=l, autojunk=False)
        # text index -> lab span.
        #
        # ⚠ A `replace` OPCODE IS NOT A WORD MAPPING. Number expansion makes
        # long replace blocks -- "86 degrees south wind at 17 mph" becomes
        # "eighty six degrees south wind at seventeen miles per hour" in one
        # opcode -- and assigning the whole block to every text index inside
        # it put `mph` on "eighty six", four words early, with the clip cut
        # from the wrong place. The block is only a SEARCH WINDOW; the token's
        # own expansion is what locates it.
        span = {}
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag == "equal":
                for k in range(i2 - i1):
                    span[i1 + k] = (j1 + k, j1 + k + 1)
            else:
                for k in range(i1, i2):
                    span[k] = (j1, j2)

        # ⭐ ORDINAL MATCHING, NOT ALIGNMENT.
        #
        # SequenceMatcher cannot align this text. A bulletin repeats
        # "wind at NN mph, gusting to NN" once per city, so the greedy matcher
        # mis-anchors and collapses 60+ text tokens onto 2 lab tokens: all six
        # `mph` in one recording resolved to the SAME span, on "eighty five".
        # Narrowing the window could not help, because the window did not
        # contain the phrase at all.
        #
        # The structure is regular instead: `mph` at text 59, 70, 82, 94...
        # and "miles per hour" at lab 71, 87, 104, 122... -- one per city, in
        # the same order. So pair the k-th source with the k-th realization
        # and ignore the alignment entirely.
        #
        # ⚠ The lab phrase can come from MORE THAN ONE source: the text says
        # `mph` six times here but the lab says "miles per hour" eight, the
        # extra two written out longhand in the text. Both spellings are
        # counted as sources, and if the two tallies still disagree the cards
        # are marked APPROXIMATE rather than silently paired off by one.
        def ordinal_map(w):
            phrases = [p for p in expect.get(w, ()) if p != w]
            if not phrases:
                return None, False
            lab_pos, src_pos = [], []
            for phrase in phrases:
                pw = phrase.split()
                n = len(pw)
                lab_pos += [(q, q + n) for q in range(len(l) - n + 1)
                            if l[q:q + n] == pw]
                # the same words written out in the text are a source too
                src_pos += [q for q in range(len(t) - n + 1)
                            if t[q:q + n] == pw]
            src_pos += [q for q, x in enumerate(t) if x == w]
            lab_pos.sort()
            src_pos.sort()
            if not lab_pos or len(lab_pos) != len(src_pos):
                return None, True
            return dict(zip(src_pos, lab_pos)), False

        omap, mismatch = {}, {}
        for w in tokens:
            m, bad = ordinal_map(w)
            omap[w] = m
            mismatch[w] = bad

        # ⭐ IS THE TIER EVEN ON THE RIGHT AUDIO HERE?
        #
        # MFA force-aligns whatever text it is handed across whatever audio it
        # is handed. Given one product's text and a file holding four, it
        # returns a complete, internally consistent alignment of the right
        # words onto the wrong sound -- and every card cut from it asks about
        # `northwest` while playing "thunderstorms". Nothing else in this deck
        # can see that: the tier and the .lab agree token for token, the phone
        # set is legal, and the clip boundaries look clean.
        #
        # The ruler is the cached Whisper pass over the SAME audio (see
        # vb_extentcheck). It resolves seconds, not milliseconds -- which is
        # the scale of this failure and useless for boundary work. Judged PER
        # CARD, not per recording: ama_...LBBHWRPPA drifts to -30 s in its last
        # 5 s while 9 of its 10 `mph` sit inside +/-0.8 s and are perfectly
        # good evidence.
        resid = EX.residuals(tp.stem)

        def locate(i, w):
            m = omap.get(w)
            if m and i in m:
                return m[i]
            j = span.get(i)
            if not j:
                return None
            if j[1] - j[0] == 1:
                return j                      # single word: unambiguous
            return (j[0], min(j[0] + 2, len(l)), "approx")
        nth = Counter()
        for i, w in enumerate(t):
            if w not in tokens:
                continue
            idx = nth[w]
            nth[w] += 1
            if seen[w] >= per_token:
                # ⚠ NO SILENT CAPS. The first deck stopped at 40 mph and 40
                # skies -- two tokens at the same round number, which is the
                # signature of a limit rather than of the data -- and read as
                # "that is all there is". Recordings are visited in name order,
                # so a cap does not sample the corpus, it truncates it at `ict`
                # and never reaches `lwx` at all.
                capped[w] += 1
                continue
            j = locate(i, w)
            if not j or j[1] <= j[0] or j[1] > len(tier):
                continue
            approx = len(j) > 2
            s0, e0 = tier[j[0]][0], tier[j[1] - 1][1]
            res, spanw = EX.local_residual(resid, s0)
            if res is not None and (abs(res) > max_resid or spanw > max_span):
                n_displaced += 1
                displaced_rec[tp.stem] += 1
                continue
            seen[w] += 1
            spoken = " ".join(x[2] for x in tier[j[0]:j[1]])
            lo = max(0, j[0] - 5)
            hi = min(len(tier), j[1] + 5)
            ctx = " ".join(x[2] for x in tier[lo:hi])
            cards.append({
                "kind": "occurrence", "word": w, "token": w,
                "recording": tp.stem, "index": idx,
                "spoken": spoken, "count": 1, "recordings": [tp.stem],
                "approx": approx, "unaligned": 0,
                "why": (f"⚠ APPROXIMATE cut -- no known expansion for {w!r}"
                        if approx else f"FE expands {w!r} to {spoken!r}"),
                "resid_s": None if res is None else round(res, 2),
                "_clip": (tp.stem, s0, e0, ctx),
            })
    # ⚠ SAY WHAT WAS DROPPED. A deck that silently loses a third of one
    # recording's cards reads as "that recording had nothing to review".
    if n_displaced:
        print(f"⚠ {n_displaced} cards dropped: the tier is displaced from the "
              f"audio there (|residual| > {max_resid}s or local span > "
              f"{max_span}s)")
        for stem, n in displaced_rec.most_common():
            print(f"    {stem:<40s} {n:3d}")
    if capped:
        print(f"⚠ {sum(capped.values())} occurrences NOT presented -- "
              f"--per-token {per_token} was reached:")
        for w, n in capped.most_common():
            print(f"    {w:<10s} {n:4d} more exist")
    return cards


def prune(cards):
    """Drop decisions whose card no longer exists.

    A `nth` rule is an attestation about one clip. When that clip turns out to
    have been cut from displaced audio the card disappears from the deck, and
    the rule it produced has to go with it -- it is a claim about a sentence the
    reviewer never actually heard. The review state goes too, so a card that
    comes back later is presented fresh rather than as "already decided".

    ⚠ Global `word` and `phrase` rules are NOT touched. They carry no recording
    and rest on the whole corpus, not on one clip.
    """
    store_p = DATA / "vb_donna_text_edits.json"
    state_p = DATA / "vb_phonefix_state.json"
    if not store_p.is_file():
        return
    store = json.loads(store_p.read_text(encoding="utf-8"))
    live = {f"{c['token']}@{c['recording']}#{c['index']}"
            for c in cards if c.get("kind") == "occurrence"}
    keep, drop = [], []
    for r in store.get("rules", []):
        if r.get("kind") != "nth":
            keep.append(r)
            continue
        k = f"{r['from']}@{r['recording']}#{r['index']}"
        (keep if k in live else drop).append(r)
    if drop:
        store["rules"] = keep
        store_p.write_text(json.dumps(store, indent=1), encoding="utf-8")
        print(f"\npruned {len(drop)} rule(s) whose card is gone:")
        for r in drop:
            print(f"    {r['from']:<10s} #{r['index']:<3d} {r['recording']:<40s}"
                  f" -> {r['to']}")
    if state_p.is_file():
        state = json.loads(state_p.read_text(encoding="utf-8"))
        n = len(state)
        state = {k: v for k, v in state.items()
                 if "@" not in k or k in live}
        if len(state) != n:
            state_p.write_text(json.dumps(state, indent=1), encoding="utf-8")
            print(f"review state {n} -> {len(state)}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-word", type=int, default=6)
    ap.add_argument("--pad", type=float, default=0.35)
    ap.add_argument("--max-words", type=int, default=120)
    ap.add_argument("--occurrences", nargs="*", default=None,
                    help="build ONE CARD PER OCCURRENCE for these tokens "
                         "instead of the suspect-word deck")
    ap.add_argument("--per-token", type=int, default=60)
    ap.add_argument("--max-resid", type=float, default=1.5,
                    help="drop a card whose tier is this far off the ASR")
    ap.add_argument("--max-span", type=float, default=3.0)
    ap.add_argument("--prune", action="store_true",
                    help="delete stored rules whose card is no longer in the "
                         "deck, and their review state")
    a = ap.parse_args()

    if a.occurrences:
        toks = {w.lower() for w in a.occurrences}
        cards = occurrence_cards(toks, a.per_token, a.pad,
                                 a.max_resid, a.max_span)
        DECK.mkdir(parents=True, exist_ok=True)
        for f in DECK.glob("*.wav"):
            f.unlink()
        n = 0
        for c in cards:
            stem, s0, e0, ctx = c.pop("_clip")
            wav = AUDIO / f"{stem}.wav"
            with wave.open(str(wav), "rb") as ww:
                sr, nf = ww.getframerate(), ww.getnframes()
                a0 = max(0, int((s0 - a.pad) * sr))
                a1 = min(nf, int((e0 + a.pad) * sr))
                ww.setpos(a0)
                pcm = ww.readframes(max(0, a1 - a0))
            # ⚠ FULL STEM. Truncating to 18 chars collided two recordings that
            # share a timestamp and differ only in their PIL, so one card
            # played another card's audio -- and the mismatch was only visible
            # because the status bar prints the filename.
            name = f"{c['token']}_{c['index']:03d}_{stem}.wav"
            with wave.open(str(DECK / name), "wb") as o:
                o.setnchannels(1)
                o.setsampwidth(2)
                o.setframerate(sr)
                o.writeframes(pcm)
            c["clips"] = [{"file": name, "stem": stem, "ctx": ctx,
                           "t": round(s0, 2)}]
            c["noaudio"] = False
            n += 1
        by = Counter(c["token"] for c in cards)
        print(f"{len(cards)} occurrence cards, {n} clips -> {DECK}")
        for k, v in by.most_common():
            print(f"  {k:<10s} {v:4d}")
        CARDS.write_text(json.dumps({"cards": cards}, indent=1),
                         encoding="utf-8")
        if a.prune:
            prune(cards)
        return 0

    sus = DATA / "vb_vocab_suspects.json"
    if not sus.is_file():
        print("run vb_vocab_audit.py first", file=sys.stderr)
        return 1
    d = json.loads(sus.read_text(encoding="utf-8"))
    score = {}
    for x in d.get("common", []):
        score[x["word"]] = {"word": x["word"], "count": x["count"],
                            "recordings": x["recordings"], "why": "vocab",
                            "unaligned": 0}
    for x in d.get("rare", []):
        score.setdefault(x["word"], {"word": x["word"], "count": x["count"],
                                     "recordings": x["recordings"],
                                     "why": "vocab", "unaligned": 0})

    # Second detector: given to the aligner, never placed by it.
    #
    # ⚠ COMPARE .lab TO THE TIER, NOT .txt. The tier is aligned from the .lab,
    # which holds the FE's REALIZED words -- `30s` is "thirty s", `mph` is
    # E-M-P-H. Comparing raw .txt against it measures front-end rewriting, not
    # alignment failure: it ranked `at`, `the`, `and`, `skies` (293 of 293) and
    # `mph` (138 of 138) as never-aligned, all of which are simply spelled
    # differently on the two sides.
    in_text, in_tier = Counter(), Counter()
    occ = defaultdict(list)
    labs = sorted(AUDIO.glob("*.lab"))
    if not labs:
        print("no .lab files -- run vb_relabel.py first", file=sys.stderr)
        return 1
    for p in labs:
        if p.stem.startswith("rvc_"):
            continue
        in_text.update(words(p.read_text(encoding="utf-8", errors="replace")))
    for tgp in sorted(TG.glob("*.TextGrid")):
        if tgp.stem.startswith("rvc_"):
            continue
        rows = word_tier(tgp)
        for i, (s, e, w) in enumerate(rows):
            lw = w.strip().lower()
            if not lw:
                continue
            in_tier[lw] += 1
            if len(occ[lw]) < a.per_word:
                ctx = " ".join(x[2] for x in rows[max(0, i - 5):i + 6]
                               if x[2].strip())
                occ[lw].append((tgp.stem, s, e, ctx))

    # ⚠ RANK ON THE RATE, NOT THE COUNT. `at` is unaligned 39 times -- out of
    # 1,938, which is 2% jitter and means nothing. Ranking on `unaligned*3 +
    # count` put it, `the` and `and` at the top of the deck and buried the
    # words that fail every single time. What matters is the FRACTION of a
    # word's occurrences the aligner could not place.
    for w, n in in_text.items():
        gap = n - in_tier.get(w, 0)
        if gap >= 3 and n >= 5 and gap / n >= 0.25:
            c = score.setdefault(w, {"word": w, "count": n, "recordings": [],
                                     "why": "unaligned", "unaligned": 0})
            c["unaligned"] = gap
            if c["why"] == "vocab":
                c["why"] = "vocab+unaligned"

    def rank(c):
        rate = c["unaligned"] / max(c["count"], 1)
        # A word no reference vocabulary has ever seen is categorically
        # suspect; an alignment failure rate is a matter of degree.
        base = 1.0 if c["why"].startswith("vocab") else 0.0
        return -(base + rate)

    cards = sorted(score.values(), key=rank)
    cards = cards[:a.max_words]
    print(f"{len(cards)} cards "
          f"({sum(1 for c in cards if 'unaligned' in c['why'])} flagged by the "
          f"alignment detector)")

    DECK.mkdir(parents=True, exist_ok=True)
    for f in DECK.glob("*.wav"):
        f.unlink()
    n_clip = 0
    for c in cards:
        c["clips"] = []
        for k, (stem, s, e, ctx) in enumerate(occ.get(c["word"], [])):
            wav = AUDIO / f"{stem}.wav"
            if not wav.is_file():
                continue
            with wave.open(str(wav), "rb") as ww:
                sr, nf = ww.getframerate(), ww.getnframes()
                s0 = max(0, int((s - a.pad) * sr))
                s1 = min(nf, int((e + a.pad) * sr))
                ww.setpos(s0)
                pcm = ww.readframes(max(0, s1 - s0))
            name = f"{c['word']}_{k:02d}.wav"
            with wave.open(str(DECK / name), "wb") as o:
                o.setnchannels(1)
                o.setsampwidth(2)
                o.setframerate(sr)
                o.writeframes(pcm)
            c["clips"].append({"file": name, "stem": stem, "ctx": ctx,
                               "t": round(s, 2)})
            n_clip += 1
        # A word with no clip is not reviewable by ear -- say so on the card
        # rather than presenting silence.
        c["noaudio"] = not c["clips"]

    CARDS.write_text(json.dumps({"cards": cards}, indent=1), encoding="utf-8")
    print(f"{n_clip} clips + cards.json -> {DECK}")
    print(f"{sum(1 for c in cards if c['noaudio'])} cards have NO audio "
          f"(word never aligned anywhere)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
