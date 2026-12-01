#!/usr/bin/env python3
"""Natural sentences that carry the phones Donna's corpus does not have.

Her corpus is 1,108 distinct words of numbers and weather. Some phones are not
thin in it, they are absent: SIX /zh/ tokens in 180,984 phone intervals, and
"should" occurs once in 40,426 words. No amount of re-alignment or boundary
repair creates a sound that was never transmitted.

    ph   ours/10k   jill/10k   ratio   units
    zh        0.4        6.4    0.06      12
    uh        2.2       29.0    0.08      72
    en        1.1       10.5    0.11      36
    jh       14.8       71.8    0.21     484

⚠ THIS IS A RETRY OF A MEASURED NEGATIVE and the reason it is allowed is
specific. The previous gap-fill ingested 24,341 converted units and measured
14.3% -> 19.0% word error, because it selected material for PHONE-PAIR coverage
out of the same weather register that lacks these phones -- those 24,341 units
contain 16 /zh/, 36 /uh/ and 12 /en/ between them. It filled nothing and
displaced real audio everywhere. Selecting for the ABSENT PHONES instead is a
different objective, and admitting only those phones is a different
intervention. See project_rvc_gapfill_negative before changing any of that.

⚠ TEXT IS NOT PHONES. Every candidate word was probed through the FE of the
synth that will render it, inside a real sentence, and 68 of 322 were rejected:
"caution" has no /zh/, "hour" no /hh/, and the FE only makes syllabic /en/
after /t/ -- "written" and "certain" yes, "open" and "sudden" no. Generated
sentences are then verified the same way and scored on what the FE ACTUALLY
produced, never on the words that were requested.

⚠ SLOTS SIT MID-SENTENCE ON PURPOSE. "Say <word> again." put its target on the
final fall and the converted audio came out at 163.6 Hz against 176.2 Hz for
long declaratives -- 1.29 st apart, straddling Donna's 169.6 Hz. A bimodal
pitch offset cannot be fixed by any global shift, so every frame here is a long
declarative ending in a neutral tail, and the frames rotate.

    python vb_phrasegen.py                 # report the yield
    python vb_phrasegen.py --write         # -> data/vb_gap_phrases.json
"""
import argparse
import json
import os
import random
import sys
from pathlib import Path
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import DATA  # noqa: E402
import vb_listen as L  # noqa: E402
import vb_fe  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

# Units needed to reach ~0.6x of jill's rate at our inventory size, expressed
# as PHONE tokens (two half-phone units each).
BUDGET = {"zh": 60, "uh": 250, "en": 90, "jh": 460}

# FE-CONFIRMED words only, tagged by the slot they can fill. Nouns carry a
# SEMANTIC class as well as a syntactic one: without it the generator produced
# "a ridge was threatened at the magic" and "a urgent foot", and an odd
# collocation is not harmless here -- the FE guesses part of speech from
# context, and a noun read as an adjective gets different stress on the very
# phone being harvested.
# ⚠ COUNTABLE vs MASS IS A SEPARATE AXIS AND OMITTING IT PRODUCED "an urgent
# damage" and "a sharp treasures". Plurals are gone entirely -- "treasures" is
# phonetically the same material as "treasure" and only fits after "every".
# Verbs are transitive only: "might look a damp jacket" needs an "at".
WORDS = {
    "zh": {
        "ABSTRACT": """measure treasure closure exposure division decision
            occasion vision conclusion collision provision regime seizure
            disclosure measurement invasion explosion revision
            illusion""".split(),
        "MASS": """leisure erosion prestige composure confusion corrosion
            supervision persuasion precision pleasure""".split(),
        "OBJECT": "television".split(),
        "PLACE": "garage enclosure".split(),
        "ADJ": "usual casual visual unusual beige".split(),
        "ADV": "usually visually casually occasionally".split(),
        "VB": "measure".split(),
    },
    "uh": {
        "OBJECT": """book cushion bulletin cookie bullet bookcase foot hood
            hook""".split(),
        "MASS": """wool sugar pudding goodness goodwill childhood output
            football wood""".split(),
        "PLACE": "bush brook lookout neighborhood".split(),
        "PERSON": "woman butcher crook wolf".split(),
        "ADJ": "good full".split(),
        "ADV": "fully".split(),
        "VB": "put pull push cook".split(),
        # ⚠ TRANSITIVE PAST TENSE ONLY. "was looked carefully" and "was took"
        # both came out of mixing past tense with past participle; the {VBN}
        # slot is neutral-only for exactly that reason.
        "VBD": "took shook understood withstood".split(),
        "MODAL": "should would could".split(),
    },
    "en": {
        "OBJECT": "button curtain".split(),
        "MASS": "cotton".split(),
        "PERSON": "kitten".split(),
        "ADJ": "certain written rotten forgotten beaten eaten".split(),
        "ADV": "certainly".split(),
        "VB": """threaten lighten frighten brighten straighten shorten sweeten
            flatten""".split(),
        "VBD": "threatened".split(),
    },
    "jh": {
        "PLACE": "bridge edge ridge region village margin".split(),
        "OBJECT": "package jacket engine jet image".split(),
        "ABSTRACT": """message journey joint budget subject project agenda
            legend average""".split(),
        "MASS": "danger energy damage logic magic".split(),
        "PERSON": "judge agent ranger".split(),
        "TIME": "January June July".split(),
        "ADJ": """large urgent general gentle giant digital original
            major""".split(),
        "ADV": "generally".split(),
        "VB": "change manage join adjust imagine judge".split(),
    },
}

# Long declaratives, slots mid-sentence, neutral tail carrying the final fall.
# {A} becomes a/an once the following word is known.
FRAMES = [
    "The {ABSTRACT} was described in detail during the meeting that followed.",
    "They {MODAL} {VB} the {OBJECT} again before the end of the working week.",
    "It became {A} {ADJ} {ABSTRACT} for the crews who had worked all night.",
    "She has {VBN} the {OBJECT} more than once since the season began.",
    "The {ADJ} {OBJECT} was {VBN} carefully while the rest of the team waited.",
    "We {ADV} {VB} the {OBJECT} whenever conditions allow it later in the year.",
    "{A} {ADJ} {OBJECT} and a smaller one were listed among the items found.",
    "He {MODAL} not {VB} the {OBJECT} until the report had been checked twice.",
    "The {ABSTRACT} was {ADV} understood by anyone who had followed it closely.",
    "Everyone {VBD} the {ADJ} {OBJECT} before the announcement was made.",
    "Our {ABSTRACT} has not changed at all since the review was completed.",
    "The crew {MODAL} have {VBN} the {OBJECT} if the weather had stayed clear.",
    "That {ADJ} {PLACE} remains a concern for the people living nearby.",
    "They {VB} the {OBJECT} slowly, and the room settles back into silence.",
    "The {MASS} at the {PLACE} was {ADV} the reason the schedule slipped again.",
    "There was little {MASS} left by the time the crew reached the site.",
    "The {PERSON} spoke about the {MASS} before the meeting was adjourned.",
    "Most of the {MASS} had been moved indoors well ahead of the storm.",
    "The {ADJ} {MASS} in the {PLACE} was noted by everyone who passed through.",
    "The {PLACE} near the crossing was {ADV} the reason the schedule slipped.",
    "You {MODAL} {VB} {A} {ADJ} {OBJECT} before the crew returns to the yard.",
    "Her {ABSTRACT} of the {PLACE} was recorded before anyone else had spoken.",
    "The {PERSON} will {VB} the {ADJ} {OBJECT} whenever the level rises again.",
    "Several people {VBD} the {OBJECT} near the {PLACE} within the same hour.",
    "It {MODAL} be {A} {ADJ} {ABSTRACT} for the families who remained here.",
    "The {ABSTRACT} and the {PLACE} were both named in the summary that followed.",
    "We have {VBN} every {OBJECT} and {ADV} adjusted the plan for next month.",
    "{A} {PERSON} was waiting at the {PLACE} shortly after the road reopened.",
    "The {ADJ} {OBJECT} kept the room steady through the middle of the day.",
    "In {TIME} the {ABSTRACT} was still the first thing anyone asked about.",
    "The {PERSON} {VBD} the {OBJECT} and left before the others arrived.",
    "{A} {ADJ} {PLACE} lay beyond the fence, well out of sight from the road.",
    "The {PERSON} said they {MODAL} {VB} the {OBJECT} before the winter set in.",
    "By {TIME} the {PLACE} had been repaired and the traffic was moving again.",
    "Nobody {VBD} the {ABSTRACT} that the {PERSON} had raised in the meeting.",
    "The {PERSON} will {VB} the {ABSTRACT} once the paperwork has been signed.",
    "{A} {ADJ} {OBJECT} arrived from the {PLACE} while the office was closed.",
    "We {VBD} the {OBJECT} and the {PERSON} carried it out to the waiting van.",
    "The {ABSTRACT} at the {PLACE} has been {ADV} handled since the spring.",
]
SLOT = ("{ABSTRACT}", "{MASS}", "{OBJECT}", "{PLACE}", "{PERSON}", "{TIME}",
        "{ADJ}", "{ADV}", "{VB}", "{VBD}", "{VBN}", "{MODAL}")

# ⚠ ORDINARY VOCABULARY FOR EVERY SLOT A TARGET DOES NOT NEED. Packing four
# target words into one frame is what produced "a full logic" and "the gentle
# jacket": the words are individually right and the collocation is not. Only
# TARGET_CAP slots per sentence draw from the target lists; the rest come from
# here, so the sentence reads as English and the target sits in a context the
# FE will parse the way it parses ordinary prose.
NEUTRAL = {
    "ABSTRACT": """report plan delay warning notice result effort request
        response increase total list record sample forecast statement question
        answer reason outcome""".split(),
    "MASS": """weather traffic equipment paperwork machinery timber cargo fuel
        water progress rainfall daylight""".split(),
    "OBJECT": """door window radio box sign gate lamp chair crate wire rope
        sack tray card frame basket""".split(),
    "PLACE": """field road harbor station valley market corner yard coast trail
        dock lane""".split(),
    "PERSON": """driver farmer teacher worker sailor painter writer doctor
        dealer trader""".split(),
    "TIME": "March April May October November".split(),
    "ADJ": """old new narrow quiet steady distant heavy wide plain sharp dry
        damp tall""".split(),
    "ADV": "slowly quietly steadily plainly quickly clearly".split(),
    "VB": """repair replace inspect deliver collect prepare restore record
        report carry""".split(),
    "VBD": """repaired replaced inspected delivered collected prepared restored
        recorded reported carried""".split(),
    # past PARTICIPLE, for the passive and perfect frames. Neutral-only: no
    # target list has a confirmed participle, and guessing one would put an
    # unprobed word into the corpus.
    "VBN": """repaired replaced inspected delivered collected prepared restored
        recorded reported carried""".split(),
    "MODAL": "might must will can".split(),
}
TARGET_CAP = 2


# ⚠ SPELLING IS NOT PRONUNCIATION HERE EITHER. "usual" begins with a vowel
# LETTER and a /y/ SOUND, so it takes "a", not "an".
_YU = ("usual", "unusual", "uniform", "unit", "universit", "use", "used",
       "useful", "utility", "european", "one")


def articles(text):
    """Resolve {A} to a/an now that the following word is known."""
    parts = text.split("{A} ")
    out = parts[0]
    for seg in parts[1:]:
        w = seg.split()[0].lower() if seg.split() else ""
        vowel = w[:1] in "aeiou" and not w.startswith(_YU)
        out += f"{'an' if vowel else 'a'} {seg}"
    return out[0].upper() + out[1:] if out else out


def fill(frame, rnd, want):
    """Fill every slot, drawing from the phone that is furthest behind.

    ⚠ NEVER TWO TARGETS IN A ROW. Most frames put {ADJ} immediately before a
    noun, so allowing both to be drawn from the target lists produced "the
    digital hood" and "a full logic" -- each word fine, the pair not. One
    target then an ordinary word reads as prose.

    ⚠ BALANCE ON THE FRACTION REMAINING, NOT THE COUNT. /jh/ needs 460 tokens
    and /zh/ needs 60, so ranking by absolute need let /jh/ win essentially
    every slot and /zh/ finished at 0 for two whole rounds.
    """
    out, used, prev_target = frame, [], False
    while True:
        hit = None
        for s in SLOT:
            if s in out:
                hit = s
                break
        if hit is None:
            return articles(out), used
        kind = hit[1:-1]
        opts = [p for p in want if WORDS[p].get(kind) and want[p] > 0]
        if prev_target or len(used) >= TARGET_CAP or not opts:
            out = out.replace(hit, rnd.choice(NEUTRAL[kind]), 1)
            prev_target = False
            continue
        opts.sort(key=lambda p: -want[p] / float(BUDGET[p]))
        p = rnd.choice(opts[:2]) if len(opts) > 1 else opts[0]
        out = out.replace(hit, rnd.choice(WORDS[p][kind]), 1)
        used.append(p)
        prev_target = True


# ⭐ WORD MODE. The phone gap is not the only gap. "tornado" occurs ZERO times
# in 40,426 word tokens, so its 14 slots are all borrowed from other words and
# the DP was offered pools of 1 and 5 -- no cost weighting can pick a better
# unit than the only one on offer. Her corpus is 1,108 words of routine
# forecast vocabulary; 36% of the stress set never appears in it at all.
#
# These frames take one content word in a varied MID-SENTENCE position, so the
# word arrives with different neighbours each time and the diphones at its
# edges get covered rather than just the word itself.
WORD_FRAMES = {
    "NOUN": [
        "The {W} was mentioned again during the briefing that followed.",
        "{A} {W} had been reported earlier by the crew near the coast.",
        "We discussed the {W} before the shift ended for the evening.",
        "There is {A} {W} in the area and the roads have not reopened.",
        "The report described {A} {W} moving slowly across the region.",
        "They said the {W} would continue through the middle of the night.",
        "It began as {A} {W} and grew steadily worse through the afternoon.",
        "The crew confirmed the {W} shortly after the equipment was fixed.",
        "Nobody expected the {W} to last as long as it eventually did.",
        "The {W} remains in place until conditions improve later this week.",
        "Residents near the {W} were advised to remain indoors overnight.",
        "A second {W} followed within the hour and the alert was extended.",
    ],
    "NOUNS": [
        "The {W} were mentioned again during the briefing that followed.",
        "Several {W} had been reported earlier by the crew near the coast.",
        "We discussed the {W} before the shift ended for the evening.",
        "There are {W} in the area and the roads have not yet reopened.",
        "The report described {W} moving slowly across the region.",
        "They said the {W} would continue through the middle of the night.",
        "The crew confirmed the {W} shortly after the equipment was fixed.",
        "Most {W} remain in place until conditions improve later this week.",
    ],
    "ADJ": [
        "The {W} conditions were mentioned during the briefing that followed.",
        "It was {A} {W} afternoon and the crew stayed close to the shore.",
        "They described {A} {W} situation developing across the region.",
        "The {W} weather continued through the middle of the night.",
        "Nobody expected conditions to become {W} quite so quickly.",
        "{A} {W} band of rain moved east of the river before midnight.",
    ],
    "VERB": [
        "They will {W} the area before the crew returns in the morning.",
        "We should {W} the equipment before conditions worsen tonight.",
        "Officials asked residents to {W} shelter until the alert ended.",
        "You may {W} the report at the office later in the week.",
        "The crew had to {W} the road before the traffic could move.",
    ],
    "VERBD": [
        "The office {W} the report shortly before the shift ended.",
        "Officials {W} the area and the alert remained in place overnight.",
        "It was {W} by the crew working near the river that afternoon.",
        "Nobody {W} the change until the following morning was well under way.",
    ],
    "GER": [
        "The band of rain was {W} east across the region overnight.",
        "Conditions were {W} steadily through the middle of the afternoon.",
        "Reports of {W} weather reached the office before the shift ended.",
        "The crew watched the storm {W} slowly toward the coast.",
    ],
    "ADV": [
        "The crew was {W} advised to remain indoors until conditions eased.",
        "It became {W} clear that the alert would remain in place overnight.",
        "Residents were told to move {W} toward the northern edge of town.",
        "The report was {W} the same as the one issued the day before.",
    ],
    "SOLO": [
        "She said {W} to the operator and returned to the control room.",
        "He offered a quiet {W} before the briefing came to an end.",
        "The message ended with {W} and the frequency went silent again.",
    ],
}

# ⭐ THE END-ON-TARGET POPULATION. Deliberately everything the frames above
# refuse to be, and kept in a SEPARATE file for exactly that reason.
#
# The mid-sentence rule exists because "Say {W} again." split the converted
# pitch 1.29 st bimodally, and a bimodal offset cannot be fixed by any global
# shift. But some scarcity IS phrase-final: measured on crsmara2, the `el` pool
# for "the international airport is closed" is 14 and for "the airport is
# international." it is 2. Mid-sentence frames cannot fill a phrase-final hole,
# so refusing to generate the position means the gap simply never closes.
#
# These are long declaratives so the fall has somewhere to start -- a one-word
# stub gives a contour the engine will never ask for. Measure pitch on this
# population ALONE before ingesting it beside the mid-sentence one.
FINAL_FRAMES = {
    "NOUN": [
        "The crew spent the rest of that evening discussing the {W}.",
        "Nobody at the office could account for the sudden {W}.",
        "By the time the shift ended they had finished the {W}.",
        "Residents near the coast were still waiting on the {W}.",
        "What reached the station that night was an unusually clear {W}.",
    ],
    "NOUNS": [
        "The crew spent the rest of that evening discussing the {W}.",
        "Reports from the northern counties mentioned several {W}.",
        "By the time the shift ended they had catalogued the {W}.",
        "What the equipment recorded overnight was a series of {W}.",
    ],
    "ADJ": [
        "Conditions across the region that afternoon were entirely {W}.",
        "By the middle of the night the situation had become {W}.",
        "Everyone at the station agreed the reading looked {W}.",
        "The change that moved in from the river was gradual and {W}.",
    ],
    "VERB": [
        "There was very little left for the crew to {W}.",
        "Before conditions worsened the office asked residents to {W}.",
        "The road stayed closed and the traffic simply could not {W}.",
    ],
    "VERBD": [
        "That was the part of the report nobody had {W}.",
        "By the following morning the alert had been {W}.",
        "The change near the coast went almost entirely {W}.",
    ],
    "GER": [
        "The band of rain east of the river kept {W}.",
        "Through the middle of the afternoon conditions went on {W}.",
    ],
    "ADV": [
        "The reading that evening was almost exactly the same, {W}.",
        "Residents were told to move toward the northern edge {W}.",
    ],
    "SOLO": [
        "The message ended and the operator quietly said {W}.",
        "Before the frequency went silent the last word was {W}.",
    ],
}


def word_mode(a, rnd):
    """Sentences built to CONTAIN specific words, in varied surroundings."""
    # ⚠ SKIP WHOLE COMMENT LINES, not tokens starting with '#'. Splitting the
    # file on whitespace turned the header prose into 25 "target words"
    # including `(36%` and `"tornado"`.
    want, pos = [], "NOUN"
    for line in open(a.words, encoding="utf-8").read().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            pos = line[1:-1].strip().upper()
            continue
        for w in line.split():
            want.append((w, pos))
    seenw = set()
    want = [(w, p) for w, p in want
            if not (w in seenw or seenw.add(w))]
    n_pos = Counter(p for _w, p in want)
    print(f"{len(want)} target words, {a.per_word} sentences each")
    print("  " + "  ".join(f"{k} {v}" for k, v in sorted(n_pos.items())) + "\n")
    table = FINAL_FRAMES if a.final else WORD_FRAMES
    if a.final:
        print("⭐ END-ON-TARGET frames: the word sits phrase-finally, on the "
              "fall.\n  Keep this population SEPARATE and measure its pitch "
              "alone before ingesting.\n")
    cand, seen = [], set()
    for w, p in want:
        frames = table.get(p) or table["NOUN"]
        for i in range(a.per_word):
            f = frames[(rnd.randrange(1 << 20) + i) % len(frames)]
            t = articles(f.replace("{W}", w))
            if t not in seen:
                seen.add(t)
                cand.append((w, t))
    kept = []
    for i in range(0, len(cand), 240):
        chunk = cand[i:i + 240]
        bodies = vb_fe.synth_bodies([t for _w, t in chunk],
                                    L.VOICES["jill"], "jill")
        for (w, t), body in zip(chunk, bodies):
            words = [x for x, _p in vb_fe.parse_word_prons(body)]
            # ⚠ THE FE MUST ACTUALLY SAY IT. An out-of-dictionary word can be
            # spelled out or dropped, and a sentence that does not contain the
            # word is worth nothing here.
            if w.lower() not in [x.lower() for x in words]:
                continue
            # ⚠ WITH --final THE WORD MUST ACTUALLY BE LAST. The FE can append
            # its own material, and a frame whose target has drifted off the
            # end is a mid-sentence example wearing the wrong label -- which is
            # precisely the population this mode exists to avoid.
            if a.final and words and words[-1].lower() != w.lower():
                continue
            kept.append({"id": f"gapwd_{len(kept):04d}", "text": t,
                         "word": w})
        print(f"  {len(kept):,} kept of {i + len(chunk):,} probed", flush=True)
    # ⭐ SIZE IS A FIRST-CLASS CONSTRAINT. The VDB is already 102 MB against
    # jill's 68, and every ingested second is 8,000 bytes that never comes
    # back. Cut by ROUND-ROBIN over words so the budget costs each word some
    # depth, rather than truncating the tail and leaving late words with none.
    bytes_each = a.sec_per_sentence * 8000.0
    if a.budget_mb is not None:
        cap = int(a.budget_mb * 1e6 / bytes_each)
        if len(kept) > cap:
            per = defaultdict(list)
            for k in kept:
                per[k["word"]].append(k)
            # ⚠ NOT sorted(), AND NOT SHUFFLED. Alphabetical order under a
            # tight budget keeps only words starting a..m, which correlates
            # with nothing phonetic; shuffling is unbiased but equally blind.
            # INPUT ORDER is the signal -- vb_elwords emits its list worst-gap
            # first, so following it spends the budget where the audit says
            # the hole is. Sorting once dropped every `ch`-final word while
            # `ch` was the 3rd-worst cell.
            order, seen_w = [], set()
            for k in kept:
                if k["word"] not in seen_w:
                    seen_w.add(k["word"])
                    order.append(k["word"])
            out = []
            depth = 0
            while len(out) < cap:
                added = 0
                for w in order:
                    if depth < len(per[w]) and len(out) < cap:
                        out.append(per[w][depth])
                        added += 1
                if not added:
                    break
                depth += 1
            print(f"\n⚠ BUDGET {a.budget_mb:.1f} MB = {cap:,} sentences; "
                  f"cut {len(kept):,} -> {len(out):,} round-robin "
                  f"({len({k['word'] for k in out})} words still covered)")
            # ⚠ Words dropped by the BUDGET are not words the FE refused, and
            # reporting them together reads as a generation failure.
            budget_cut = ({k["word"] for k in kept}
                          - {k["word"] for k in out})
            if budget_cut:
                print(f"  {len(budget_cut)} word(s) dropped by the budget, "
                      f"NOT by the FE — raise --budget-mb to include them")
            kept = out
            for i, k in enumerate(kept):
                k["id"] = f"gapwd_{i:04d}"
    print(f"\nestimated VDB growth: {len(kept) * bytes_each / 1e6:.1f} MB "
          f"({len(kept):,} x {a.sec_per_sentence:.2f}s at 8 kHz u-law)")

    got = Counter(k["word"] for k in kept)
    missing = [w for w, _p in want if not got.get(w)]
    print(f"\n{len(kept):,} sentences covering {len(got)}/{len(want)} words")
    if missing:
        label = ("never generated (FE rejection or budget)"
                 if a.budget_mb is not None else "the FE never said")
        print(f"⚠ {label}, {len(missing)}: {' '.join(missing[:20])}")
    if a.write:
        # ⚠ THE DEFAULT NAME IS FIXED PER MODE AND WILL OVERWRITE THE LAST
        # GENERATION'S RECORD. Running --final a second time silently replaced
        # the 566-sentence list that produced every `rvc_gapwd_*` recording in
        # the corpus. The AUDIO and segs survive (the build reads those), but
        # the record of what was asked for does not. Pass --out for anything
        # that is not a straight redo.
        p = Path(a.out) if a.out else DATA / (
            "vb_gap_words_final_phrases.json" if a.final
            else "vb_gap_words_phrases.json")
        if not a.out and p.is_file():
            print(f"⚠ overwriting {p.name} -- pass --out to keep both")
        p.write_text(json.dumps({"rows": kept}, indent=1), encoding="utf-8")
        print(f"\n-> {p}")
    else:
        print("\nreport only -- re-run with --write")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--words", default=None,
                    help="file of WORDS her corpus lacks; generate sentences "
                         "containing them instead of phone-targeted ones")
    ap.add_argument("--per-word", type=int, default=6)
    ap.add_argument("--budget-mb", type=float, default=None,
                    help="cap the generated set at this many MB of VDB "
                         "growth. The VDB is u-law at 8 kHz = 8,000 B/s, and "
                         "a generated sentence measures 3.09 s = 24.7 KB "
                         "(n=30 jill renders), so 1 MB is about 40 sentences. "
                         "Allocation is ROUND-ROBIN over target words, so a "
                         "cut costs each word depth rather than costing some "
                         "words everything.")
    ap.add_argument("--sec-per-sentence", type=float, default=3.09,
                    help="measured, not assumed; re-measure if the frames "
                         "change length")
    ap.add_argument("--final", action="store_true",
                    help="with --words: place the target word PHRASE-FINALLY "
                         "instead of mid-sentence, for scarcity that is "
                         "specific to the fall (e.g. word-final syllabic /l/, "
                         "pool 14 mid-sentence vs 2 phrase-final). Writes a "
                         "SEPARATE file; measure its pitch on its own.")
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--out", default=None,
                    help="where to write; the per-mode default OVERWRITES the "
                         "previous generation's record")
    ap.add_argument("--seed", type=int, default=20260814)
    ap.add_argument("--rounds", type=int, default=6)
    ap.add_argument("--per-round", type=int, default=180)
    a = ap.parse_args()

    rnd = random.Random(a.seed)
    if a.words:
        return word_mode(a, rnd)
    want = dict(BUDGET)
    got = Counter()
    kept, seen = [], set()

    for rd in range(a.rounds):
        if all(v <= 0 for v in want.values()):
            break
        cand = []
        for _ in range(a.per_round * 3):
            f = FRAMES[rnd.randrange(len(FRAMES))]
            text, _u = fill(f, rnd, want)
            if text and text not in seen:
                seen.add(text)
                cand.append(text)
            if len(cand) >= a.per_round:
                break
        if not cand:
            break
        # ⚠ SCORE ON THE FE'S OUTPUT, NOT ON THE WORDS REQUESTED.
        bodies = vb_fe.synth_bodies(cand, L.VOICES["jill"], "jill")
        added = 0
        for text, body in zip(cand, bodies):
            c = Counter()
            for _w, prons in vb_fe.parse_word_prons(body):
                for _st, ph in prons:
                    c[ph] += 1
            gain = sum(c[p] for p in want if want[p] > 0)
            if gain <= 0:
                continue
            kept.append({"id": f"gapph_{len(kept):04d}", "text": text,
                         "phones": {p: c[p] for p in BUDGET if c[p]}})
            for p in BUDGET:
                got[p] += c[p]
                want[p] = BUDGET[p] - got[p]
            added += 1
        print(f"  round {rd + 1}: +{added} sentences   "
              + "  ".join(f"{p} {got[p]}/{BUDGET[p]}" for p in BUDGET),
              flush=True)

    print(f"\n{len(kept):,} sentences, "
          f"{sum(len(k['text'].split()) for k in kept):,} words")
    print(f"{'ph':<5s}{'target':>8s}{'got':>8s}{'per sent':>10s}")
    for p in BUDGET:
        print(f"{p:<5s}{BUDGET[p]:8d}{got[p]:8d}"
              f"{got[p] / max(len(kept), 1):10.2f}")
    other = Counter()
    for k in kept:
        for w in k["text"].lower().replace(".", "").replace(",", "").split():
            other[w] += 1
    print(f"\n{len(other):,} distinct words; most frequent: "
          + " ".join(f"{w}:{c}" for w, c in other.most_common(10)))
    print("\nsamples:")
    for k in kept[:6]:
        print(f"  {k['text']}")

    if a.write:
        p = DATA / "vb_gap_phrases.json"
        p.write_text(json.dumps({"budget": BUDGET, "got": dict(got),
                                 "rows": kept}, indent=1), encoding="utf-8")
        print(f"\n-> {p}")
    else:
        print("\nreport only -- re-run with --write")
    return 0


if __name__ == "__main__":
    sys.exit(main())
