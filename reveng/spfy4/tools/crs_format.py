"""CRS broadcast-format normaliser for NWS reference transcripts.

WHY THIS EXISTS
---------------
Reference transcripts come from Whisper, and Whisper transcribes what it
HEARS as ordinary prose. The text that was actually fed to Speechify by the
NWS Console Replacement System is not ordinary prose: it carries punctuation
as PHRASE-BREAK MARKUP. A period after "has issued a tornado warning for" is
not a sentence boundary a human would write -- it is an instruction to Tom to
break there.

So a Whisper transcript is wrong in two independent ways:

  1. word errors ("a .m.", "3 .04") -- audible nonsense when synthesised
  2. missing markup -- the words can be perfect and the PHRASING still wrong,
     because the breaks that drive Tom's prosody are not in the text

(2) is the dangerous one: it is invisible in a word-level diff, and it means
every prosody comparison against S4 has been made with the wrong phrase
structure on our side. Compare `project_svr_kec65_2026_07_01`, which
independently concluded the pause plan was the delta on whole bulletins.

Speechify Tom was tuned on in-format text. Out-of-format input both signals a
bad transcript AND synthesises badly, which is why this class of error kept
being mistaken for an engine defect.

STATUS: the rule table below is INCOMPLETE. The user has more rules. Add them
to RULES; each entry is (name, severity, pattern, replacement_or_None, note).
replacement None = flag only, do not auto-fix.

    python crs_format.py                 # audit every reference
    python crs_format.py --fix <stem>    # print the normalised text
"""
import argparse
import json
import re
import sys
from pathlib import Path

def _resolve_ref_dirs():
    """Every reference dir that exists, in preference order.

    /home/wags/ctmp gets wiped; the backup under /home/wags/ctmp/nomorekillmyvibe/ survives
    it. Search both rather than hardcoding one and reporting "no transcript"
    when the files are simply elsewhere. SPFY4_REFS overrides.
    """
    import os
    out = []
    env = os.environ.get("SPFY4_REFS")
    if env:
        out.append(Path(env))
    out += [
        Path(__file__).resolve().parent.parent / "data" / "extra_refs",
        Path(r"/home/wags/ctmp/extra_refs"),
        Path(r"/home/wags/ctmp/nws_direct"),
        Path(r"/home/wags/ctmp/nomorekillmyvibe/extra_refs"),
        Path(r"/home/wags/ctmp/nomorekillmyvibe/nws_direct"),
    ]
    return [d for d in out if d.is_dir()] or out[-2:]


REF_DIRS = _resolve_ref_dirs()

# --------------------------------------------------------------------------
# Ordered rewrite rules. ORDER MATTERS: times are normalised before the
# punctuation rules, because the punctuation rules match on "AM"/"PM".
# --------------------------------------------------------------------------
RULES = [
    # ---- word/format errors: certainly not what was broadcast -------------
    # Times read like a digital clock: "3:15 AM". Verified against the engine
    # by rendered word count -- "3:15 AM" gives 8 words ("three fifteen"),
    # while the raw NWS product form "315 AM" gives 9 (digit-by-digit). On
    # whole hours the bare form is used: "4 AM", NOT "4:00 AM". Those two
    # render IDENTICALLY (7 words, 2.18 s), so this is a canonical-form
    # choice rather than an audible one -- but keep it consistent so a
    # transcript diff means something.
    #
    # NB: `m\.?` NOT `m\s*\.?`. With the `\s*` the match ran past "AM" and
    # ate the following SPACE, so a second pass over already-clean text
    # produced "3:04 AMEastern". These rules must be idempotent.
    ("time_oclock", "SEVERE",
     r"\b(\d{1,2})\s*[.:]\s*00\s*(a|p)\s*\.?\s*m\.?",
     lambda m: f"{int(m.group(1))} {m.group(2).upper()}M",
     "'4:00 a.m.' -> '4 AM'; o'clocks drop the minutes entirely"),
    ("time_hhmm", "SEVERE",
     r"\b(\d{1,2})\s*[.:]\s*(\d{2})\s*(a|p)\s*\.?\s*m\.?",
     lambda m: f"{int(m.group(1))}:{m.group(2)} {m.group(3).upper()}M",
     "'3 .04 a .m.' -> '3:04 AM'; times read like a digital clock"),
    ("time_hour_only", "SEVERE",
     r"\b(\d{1,2})\s*(a|p)\s*\.\s*m\s*\.",
     lambda m: f"{int(m.group(1))} {m.group(2).upper()}M",
     "'4 a .m.' -> '4 AM'; bare hour + meridian, no leading zero"),
    # The lookbehind is load-bearing: without it this rule re-matched the
    # MINUTES of an already-normalised time ("3:04 AM" -> "04 AM" -> "4 AM",
    # giving "3:4 AM"). Only leading-zero minutes showed the damage, so it
    # would have passed a casual eyeball on 3:15 and 3:45.
    ("time_runtogether", "HIGH",
     r"(?<![:\d])\b(\d{1,2})\s?(am|pm)\b",
     lambda m: f"{int(m.group(1))} {m.group(2).upper()}",
     "'4am' -> '4 AM'"),

    # ---- proper nouns -----------------------------------------------------
    ("the_villages", "HIGH",
     r"\bthe villages\b",
     lambda m: "The Villages",
     "'the villages' is the place name The Villages, FL"),

    # ---- CRS phrase-break markup -----------------------------------------
    ("office_comma", "MARKUP",
     r"\b(The National Weather Service in [A-Z][a-z]+(?:\s[A-Z][a-z]+)*)\s+has\b",
     lambda m: f"{m.group(1)}, has",
     "comma after the issuing office ID"),
    ("product_for_period", "MARKUP",
     r"\b(has issued a [a-z ]*?(?:warning|watch|advisory|statement)) for\s+",
     lambda m: f"{m.group(1)} for. ",
     "period between the product name and its 'for' clause"),
    # Same shape as product_for_period: a header phrase takes a period and the
    # list that follows starts a new phrase. Unlike that rule the next word is
    # lower-case in the transcript, so it has to be capitalised too.
    # Idempotent: after the rewrite "include" is followed by "." not \s.
    # A SECTION HEADER takes a period and its content starts a new phrase.
    # Known members of this class so far: "Expected hazards include",
    # "Timing". ("Spotter information statement" already arrives with one.)
    # The timing-residual detector independently flagged the "Timing,"
    # sentence at +0.63s / +60% before the rule was confirmed, so this class
    # is worth extending as more headers turn up.
    ("hazards_include_period", "MARKUP",
     r"\b(Expected hazards include)\s+(\w)",
     lambda m: f"{m.group(1)}. {m.group(2).upper()}",
     "'Expected hazards include.' takes a period before the hazard list"),
    ("timing_header_period", "MARKUP",
     r"\bTiming\s*,\s*(\w)",
     lambda m: f"Timing. {m.group(1).upper()}",
     "'Timing.' is a section header, not a comma clause"),
    ("near_period", "MARKUP",
     r"\b(will be near)\s+(?![A-Z]?\.)",
     lambda m: f"{m.group(1)}. ",
     "'The tornado will be near.' takes a period before the location list"),
    # ⚠ The trailing lookahead is load-bearing. Without it this also rewrote
    # "At 3:04 AM Eastern Standard Time, National Weather Service Doppler
    # radar indicated..." -- which takes a COMMA. The rule is only about the
    # location list after "will be near.", where each entry is
    # "<place> by <time>", so require the next clause to contain " by ".
    ("location_arrival_period", "MARKUP",
     r"(\b(?:AM|PM)\s+(?:Eastern|Central|Mountain|Pacific|Atlantic)"
     r"\s+(?:Standard|Daylight)\s+Time)\s*,\s*"
     r"(?=[A-Z][\w' ]{0,40}?\s+by\s+\d)",
     lambda m: f"{m.group(1)}. ",
     "each location/arrival-time pair is period-separated, not comma"),
    ("last_location_period", "MARKUP",
     r",\s*(until\s+\d)",
     lambda m: f". Until {m.group(1)[6:].lstrip()}",
     "last location in the affected-areas list ends with a period, "
     "and 'Until' starts a new phrase"),

    # 'dot' is Whisper hearing a punctuation mark spoken aloud, so it is
    # removed outright. CONFIRMED as a real failure mode, not a guess: the
    # FE turns "a .m." into the spoken words "a dot", so the stray period
    # was being VERBALISED. "At 3 .04 a .m. ..." renders 11 words against
    # the correct 9.
    #
    # ⚠ Caveat: in NWS product text a leading '.' also marks a section
    # header (".DAY ONE..."). Deleting the token loses that break. If a
    # transcript shows 'dot' at a section boundary it should become a
    # phrase break, not vanish -- not yet distinguished here.
    ("literal_dot", "SEVERE", r"\s*\bdot\b", lambda m: "",
     "literal 'dot' -- a punctuation mark Whisper heard spoken; the FE "
     "verbalises it, so it must not reach the synthesiser"),

    # ---- flag only, do not auto-fix --------------------------------------
    # Confirmed "miles AN hour" is correct for NWS_Warning, but the user
    # notes it varies by product, so it stays a prompt rather than a rewrite.
    ("mph_expansion", "ASK", r"\bmiles an hour\b", None,
     "'miles an hour' -- correct HERE, but varies by product. Confirm "
     "against the audio; never auto-rewrite."),
    ("bare_numeral", "ASK", r"\b\d+\b", None,
     "bare numeral -- confirm it matches how the bulletin writes it."),
    ("word_repeat", "ASK", r"\b(\w+)\s+\1\b", None,
     "immediate word repetition -- often an ASR stutter, sometimes real."),
]

SEV_ORDER = {"SEVERE": 0, "HIGH": 1, "MARKUP": 2, "PLACE": 3, "ASK": 4}

# --------------------------------------------------------------------------
# Place-name validation.
#
# Punctuation repair cannot catch a MISHEARD PLACE NAME, and those are the
# errors most likely to survive every other check: they are plausible English,
# they sit in grammatical positions, and only local knowledge rejects them.
# Every place must clear two gates:
#
#   1. CWA  -- is it inside the issuing office's county warning area?
#   2. real -- does it exist, and is it spelled right (not a Whisper mangle)?
#
# ⚠ NOTHING here is asserted as verified. Names carry a status and unverified
# ones are reported loudly. A silently-trusted allowlist would recreate
# exactly the failure this file exists to prevent.
# --------------------------------------------------------------------------
PLACES_DB = Path(__file__).with_name("crs_places.json")

OFFICE_RE = re.compile(r"National Weather Service in ([A-Z][a-zA-Z ]+?)\s*,?\s+has",
                       re.I)
# Affected-areas list: "This includes the cities of A, B, C."
CITIES_RE = re.compile(r"includes? the cities of\s+(.+?)(?:\.|$)", re.I)
# Arrival list after "will be near.": "<place> by <time>"
NEAR_RE = re.compile(r"\.\s*([A-Z][\w' ]{2,40}?)\s+by\s+\d", re.M)
COUNTY_RE = re.compile(r"\b((?:[A-Z][a-z]+\s+)+County)\b")


def load_places():
    if PLACES_DB.exists():
        return json.loads(PLACES_DB.read_text())
    return {}


def extract_places(text):
    """(office, [place]) -- names the transcript asserts, for checking."""
    mo = OFFICE_RE.search(text)
    office = mo.group(1).strip() if mo else None
    names = []
    mc = CITIES_RE.search(text)
    if mc:
        for chunk in re.split(r",|\band\b", mc.group(1)):
            n = chunk.strip(" .")
            if n:
                names.append(n)
    for m in NEAR_RE.finditer(text):
        for chunk in re.split(r"\band\b", m.group(1)):
            n = chunk.strip(" .")
            if n:
                names.append(n)
    names += [m.group(1).strip() for m in COUNTY_RE.finditer(text)]
    seen, out = set(), []
    for n in names:
        k = n.lower()
        if k not in seen:
            seen.add(k)
            out.append(n)
    return office, out


def check_places(text):
    """[(place, status, note)] -- status one of ok / UNVERIFIED / NOT-IN-CWA."""
    office, names = extract_places(text)
    if not names:
        return office, []
    db = load_places()
    entry = db.get(office or "", {})
    known = {k.lower(): v for k, v in entry.get("places", {}).items()}
    out = []
    for n in names:
        rec = known.get(n.lower())
        if rec is None:
            out.append((n, "UNVERIFIED",
                        f"not in the list for office '{office}' -- confirm it "
                        f"exists, is spelled right, and is inside the CWA"))
        elif rec.get("status") != "verified":
            out.append((n, "UNVERIFIED", rec.get("note", "status not set")))
        elif not rec.get("in_cwa", False):
            out.append((n, "NOT-IN-CWA",
                        f"verified real but outside {office}'s CWA -- likely "
                        f"the wrong office or a mishear"))
        else:
            out.append((n, "ok", rec.get("note", "")))
    return office, out


def load_text(stem):
    for d in REF_DIRS:
        p = d / f"{stem}.words.json"
        if p.exists():
            w = json.loads(p.read_text())
            return " ".join(x["word"] for x in w), p
    raise SystemExit(f"no transcript for {stem}")


def audit(text):
    """Return [(name, sev, count, note, examples)] without modifying text.

    A rewrite rule is only reported when applying it would actually CHANGE
    the text. Matching is not enough: several patterns still match their own
    output (`time_hhmm` matches the "3:04 AM" it just produced), which
    previously made a fully-corrected transcript report a page of SEVERE
    flags. Flag-only rules (replacement None) always report.
    """
    out = []
    for name, sev, pat, rep, note in RULES:
        m = re.findall(pat, text, flags=re.I)
        if not m:
            continue
        if rep is not None and re.sub(pat, rep, text, flags=re.I) == text:
            continue                      # idempotent here: nothing to fix
        ex = [x if isinstance(x, str) else "".join(x) for x in m[:4]]
        out.append((name, sev, len(m), note, ex))
    out.sort(key=lambda r: SEV_ORDER[r[1]])
    return out


def normalise(text):
    """Apply every auto-fixable rule in order. Returns (text, [applied])."""
    applied = []
    for name, sev, pat, rep, _note in RULES:
        if rep is None:
            continue
        new, n = re.subn(pat, rep, text, flags=re.I)
        if n:
            applied.append((name, n))
            text = new
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"\s+([.,])", r"\1", text)
    text = re.sub(r"\.\s*\.", ".", text)
    return text.strip(), applied


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fix", metavar="STEM",
                    help="print the normalised text for one reference")
    ap.add_argument("--diff", metavar="STEM",
                    help="show before/after sentence by sentence")
    a = ap.parse_args()

    if a.fix or a.diff:
        stem = a.fix or a.diff
        text, _p = load_text(stem)
        new, applied = normalise(text)
        if a.fix:
            print(new)
            return 0
        print(f"=== {stem}: {len(applied)} rule(s) fired ===")
        for nm, n in applied:
            print(f"    {nm} x{n}")
        print("\n--- BEFORE ---");  print(text)
        print("\n--- AFTER ----");  print(new)
        print("\n--- REMAINING FLAGS ---")
        for nm, sev, cnt, note, ex in audit(new):
            print(f"  [{sev}] {nm} x{cnt}: {note}\n        e.g. {ex}")
        office, places = check_places(new)
        print(f"\n--- PLACE NAMES (office: {office or 'unknown'}) ---")
        for n, status, note in places:
            print(f"  [{status:11s}] {n}" + (f"  -- {note}" if note else ""))
        bad = [p for p in places if p[1] != "ok"]
        if bad:
            print(f"\n  ⚠ {len(bad)}/{len(places)} place name(s) NOT cleared. "
                  f"Punctuation repair cannot catch a misheard place name.")
        return 0

    stems = sorted({p.stem.replace(".words", "")
                    for d in REF_DIRS for p in d.glob("*.words.json")})
    print(f"{'reference':32s} {'words':>6s}  worst    flags")
    print("-" * 76)
    for s in stems:
        text, _p = load_text(s)
        hits = audit(text)
        worst = hits[0][1] if hits else "clean"
        print(f"{s:32s} {len(text.split()):6d}  {worst:8s} "
              + ", ".join(f"{h[0]}x{h[2]}" for h in hits[:5]))
    print("\nRun --diff <stem> for the full before/after on one reference.")
    print("⚠ RULES is INCOMPLETE -- more CRS rules are known but not yet "
          "encoded.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
