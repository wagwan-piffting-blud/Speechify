"""The CRS VIP pre-processor stage, between the NWS product text and Speechify.

Source: `vip_dicta.txt` in the repo root, archived from
web.archive.org/.../nws.noaa.gov/ops2/crs/document/vip_dicta.txt — compiled at
WFO LOX, last updated 16 June 2002. The format is genuine: `examples/
vip20guide2.pdf` (VIP v2.0 User's Guide) documents exactly this syntax —
`TARGET,SUBSTITUTION`, `@` digit wildcards, `\\!pNNN` pauses, `\\![SPR]` values,
maximal-munch left to right, general `@` rules placed BELOW specific ones.

⚠⚠ THIS FILE IS A WORKSHEET, NOT A DEPLOYED CONFIG. RECONCILED 2026-08-12.
------------------------------------------------------------------------
This module used to apply all 505 entries wholesale and called itself "the
missing stage". That was wrong, and the operations manual is what settles it:

  * The documented `opsub.dic` format has **no comment syntax**. `vip_dicta.txt`
    is full of `#` annotations, so it cannot be a deployed dictionary — it is
    the worksheet its own title ("VIP DICTIONARY/PRE-PROCESSOR HELP LIST")
    says it is, produced by the manual's p32 porting workflow: audition each
    word, toggle male/female, write a correction into one of the dictionaries.
  * There is **no per-voice dictionary**. Manual p5 and p17, verbatim:
    "Changes made to the local dictionary affect both male & female voice
    types." So `# "ok" for donna, craig has trouble` is an AUDITION RECORD,
    not a runtime condition — it says the respelling survived the female voice
    and mangled the male one.
  * 13 keys carry conflicting values (`cloudy` five, `sunny` five, `buoy`
    three). They cannot all have applied, and the file has no precedence rule.

What wholesale application was actually doing, measured before this change:

    MOSTLY CLOUDY TODAY.           -> MOSTLY 1klWF.0Fi TODAY.
    WINDS 15 TO 25 MPH.            -> wihnds 15 TO 30 miles-an-hour.
    ...WEATHER SERVICE LINCOLN IL  -> ...WEATHER SERVICE link in IL

The first is line 15, an SPR **missing its `\\![ ]` wrapper**, so it was not
recognised as SPR and won the `cloudy` duplicate on file order — the FE was
handed literal characters. The second is a CONTENT rewrite: it changes the
forecast wind speed in text that was being measured for DURATION.

So `apply()` now defaults to the SAFE subset only — unique key, no conflict,
not voice-marked — with content rewrites and SPR values off. Pass them
explicitly to test a hypothesis; do not get them by accident.

⚠ SCOPE: WFO **LOX**, 2002. Evidence of the MECHANISM and of the general digit
rules, not a transcript of what any other office used. mph is already known to
be per-office. Treat a match as support and a mismatch as "that office
differed", never as proof either way.

⚠ ORDER: longest literal first, digit patterns last, per the manual's
precedence rule — NOT file order.
"""
import collections
import re
from pathlib import Path

DICT_PATH = Path(__file__).resolve().parents[4] / "vip_dicta.txt"


def _pattern_to_regex(src):
    """'@@@ AM' -> compiled r'\\b(\\d)(\\d)(\\d) AM\\b' with capture groups.

    Boundaries are conditional on the edge character being alphanumeric, so
    'B@@' cannot fire inside a word while '-@' and '+@' still match — the
    manual (p22) treats ',' and '+' as word boundaries in their own right.
    """
    out, groups = [], 0
    for ch in src:
        if ch == "@":
            out.append(r"(\d)")
            groups += 1
        else:
            out.append(re.escape(ch))
    lead = r"\b" if (src[:1].isalnum() or src[:1] == "@") else ""
    tail = r"\b" if (src[-1:].isalnum() or src[-1:] == "@") else ""
    return re.compile(lead + "".join(out) + tail, re.I), groups


def _repl_to_template(dst, groups):
    """'@:@@ Ay em' -> '\\1:\\2\\3 Ay em' consuming groups in order."""
    out, i = [], 0
    for ch in dst:
        if ch == "@":
            i += 1
            out.append(f"\\{i}" if i <= groups else "@")
        else:
            out.append(ch.replace("\\", "\\\\") if ch == "\\" else ch)
    return "".join(out)


def parse(path=None):
    """-> [dict(pat, rep, kind, note, voice)] in FILE ORDER.

    ⚠ The trailing annotation is DATA, not noise. Two entries carry
    `"ok" for donna, craig has trouble`. Per the operations manual there is no
    per-voice dictionary, so that is an AUDITION result: the respelling worked
    on the female voice and failed on the male one. Stripping it — as the old
    `load()` did, with `raw.split("#")[0]` — silently promoted a respelling
    known to break the male voice into Tom's text.

    The repo copy writes these as `# ...`; the untouched original at
    /home/wags/ctmp/vip_dicta.orig.txt uses `{...}`. Both forms are read.
    """
    out = []
    p = Path(path or DICT_PATH)
    for ln in p.read_text(encoding="utf-8", errors="replace").splitlines():
        s = ln.rstrip()
        if not s.strip() or s.lstrip().startswith("#"):
            continue
        note = None
        m = re.search(r"\{(.*?)\}", s)
        if m:
            note = m.group(1).strip()
            s = s[:m.start()].rstrip()
        else:
            m = re.search(r"\s+#\s*(.*)$", s)
            if m:
                note = m.group(1).strip()
                s = s[:m.start()].rstrip()
        if "," not in s:
            continue
        a, b = s.split(",", 1)
        a, b = a.strip(), b.strip()
        if not a:
            continue
        if "\\![" in b:
            kind = "spr"
        elif "\\!p" in b:
            kind = "pause"
        elif "@" in a:
            kind = "digit"
        elif re.search(r"\d", a) and re.search(r"\d", b) \
                and a.lower() != b.lower():
            kind = "content"
        else:
            kind = "respell"
        low = (note or "").lower()
        voice = "donna" if "donna" in low else None
        out.append({"pat": a, "rep": b, "kind": kind, "note": note,
                    "voice": voice})
    return out


def split(entries=None):
    """-> (safe, ambiguous, excluded).

    safe       one value for its key, not marked for another voice
    ambiguous  key carries conflicting values: the menu. NOT resolvable from
               the file, so never apply one silently
    excluded   voice-marked; applying these to the male voice is applying a
               respelling the worksheet records as FAILING on it
    """
    entries = entries if entries is not None else parse()
    # A key repeated with the SAME value is a duplicate line, not a conflict;
    # counting those as ambiguous would overstate the problem.
    vals = collections.defaultdict(set)
    for e in entries:
        vals[e["pat"].lower()].add(e["rep"])
    safe, amb, exc, seen = [], [], [], set()
    for e in entries:
        k = e["pat"].lower()
        if e["voice"]:
            exc.append(e)
        elif len(vals[k]) > 1:
            amb.append(e)
        elif k in seen:
            continue
        else:
            seen.add(k)
            safe.append(e)
    return safe, amb, exc


def load(path=None):
    """[(kind, key, value)] for the SAFE subset only.

    ⚠ Semantics CHANGED 2026-08-12. This used to return all 505 entries with
    comments stripped, which is how `cloudy -> 1klWF.0Fi` reached the FE. It
    now returns only entries with a single unambiguous value. Callers wanting
    the full list must say so via `parse()`.
    """
    return [(e["kind"], e["pat"], e["rep"]) for e in split(parse(path))[0]]


def apply(text, entries=None, content=False, spr=False, pause=False):
    """Apply the dictionary to `text`. -> (text, [(pat, rep, n)]).

    Defaults are deliberately the conservative ones:

      entries=None  the SAFE subset. The ambiguous menu items are NOT applied,
                    because resolving them by file order is an arbitrary choice
                    that would make the output look verbatim while being partly
                    invented.
      content=False the 22 rewrites that change WORDS rather than pronunciation
                    ('15 TO 25 MPH' -> '15 to 30 MPH', LOX rounding its own
                    wind ranges) stay off. Applying them to another office's
                    text edits the forecast.
      spr=False     `\\![...]` values are pronunciation, and our FE has its own
                    lexicon. Also: an SPR that is malformed is SILENTLY IGNORED
                    by Speechify (manual p14), so a bad one looks like "no
                    effect" rather than "rejected".
      pause=False   `\\!pNNN` is CRS configuration, not an engine property.

    Ordering follows the manual, not file order: longest literal first so
    "4:00 AM" beats "AM", then digit patterns last so explicit forms win over
    the general `@` ones.
    """
    if entries is None:
        entries = split()[0]
    skip = set()
    if not content:
        skip.add("content")
    if not spr:
        skip.add("spr")
    if not pause:
        skip.add("pause")
    use = [e for e in entries if e["kind"] not in skip]

    lits = [e for e in use if e["kind"] != "digit"]
    digs = [e for e in use if e["kind"] == "digit"]
    lits.sort(key=lambda e: -len(e["pat"]))

    applied = []
    for e in lits:
        pat = re.compile(r"(?<!\w)" + re.escape(e["pat"]) + r"(?!\w)", re.I)
        text, n = pat.subn(e["rep"].replace("\\", "\\\\"), text)
        if n:
            applied.append((e["pat"], e["rep"], n))
    for e in digs:
        rx, g = _pattern_to_regex(e["pat"])
        text, n = rx.subn(_repl_to_template(e["rep"], g), text)
        if n:
            applied.append((e["pat"], e["rep"], n))
    return re.sub(r"\s+", " ", text).strip(), applied


# --------------------------------------------------- broadcast body -------
# ⚠ `BODY_START` is GONE. It required "NATIONAL WEATHER SERVICE (IN|AT)
# <place>" -- the WARNING-product form -- and matched 0 of 967 routine
# products, which use the bare office line. Because the old code fell back to
# the untouched `raw` on a miss, the WMO heading and AWIPS PIL reached the FE
# 100% of the time and were spoken character by character. Do not reintroduce
# a single-anchor cut: warnings and routine products need different treatment,
# which is exactly what strip_envelope() encodes.
#
# Trailers strip_envelope does NOT own, because they are warning-product
# specifics rather than envelope: the polygon and motion vectors, and the
# "&&" segment marker. ($$ and NNNN it does own.)
TRAILERS = re.compile(r"LAT\.\.\.LON|TIME\.\.\.MOT\.\.\.LOC|^&&", re.M)

# vip_format lives one level up, in tools/. Imported by explicit path rather
# than a bare `import vip_format` so this works whichever directory the caller
# started from, and fails with a readable message instead of a NameError deep
# inside broadcast_body().
try:
    import sys as _sys
    _TOOLS = str(Path(__file__).resolve().parent.parent)
    if _TOOLS not in _sys.path:
        _sys.path.insert(0, _TOOLS)
    from vip_format import strip_envelope as _strip_envelope
except ImportError as _e:      # pragma: no cover - environment problem
    raise ImportError(
        f"spfy4m.vip_dict needs tools/vip_format.py for broadcast_body(); "
        f"looked in {_TOOLS}: {_e}") from _e


def broadcast_body(raw):
    """The part of an NWS product that CRS actually speaks.

    ⚠⚠ REWRITTEN 2026-08-12 — the previous implementation FAILED OPEN and had
    never worked. Its `BODY_START` anchor matched **0 of 967** recovered
    products, and on a miss it returned the untouched `raw`, so the WMO
    heading and AWIPS PIL reached the FE 100% of the time and were spoken
    character by character. Any duration or word-count number taken through
    this function BEFORE that date is suspect.

    The cause: the anchor required "NATIONAL WEATHER SERVICE **IN|AT**
    <place>", which is the WARNING-product form, where that sentence really is
    the first thing broadcast ("...HAS ISSUED A TORNADO WARNING..."). Routine
    products -- ZFP, CWF, CLI, HWO, i.e. the corpus -- write the bare office
    line instead:

        000
        FZUS51 KAKQ 050838          <- WMO abbreviated heading
        CWFAKQ                      <- AWIPS PIL
        COASTAL WATERS FORECAST     <- product type
        NATIONAL WEATHER SERVICE WAKEFIELD VA   <- bare form: no IN/AT
        337 AM EST FRI NOV 5 2004

    Distribution of the word after "NATIONAL WEATHER SERVICE" across the 967:
    JACKSONVILLE 314, LOS 96, FLAGSTAFF 83, CLEVELAND 48, ... and IN/AT ZERO.

    ⚠ Making IN|AT optional would NOT have fixed it: the anchor cuts AT the
    line it matches, so the bare form would have promoted the office line and
    the timestamp into spoken text. The two product families need different
    treatment, which is why this now delegates to
    `vip_format.strip_envelope()` rather than carrying a second, weaker
    header-stripper that drifts from it.

    ⚠ Everything above the body proper is routing header: the WMO line, the
    AWIPS PIL, the UGC and VTEC block, "BULLETIN - IMMEDIATE BROADCAST
    REQUESTED", the product-type line, the office line and the timestamp.
    NONE of it is broadcast.

    Getting this wrong is not cosmetic. Line-by-line regexes previously let
    the header through, so renders SPOKE "W U U S 5 1  K A K Q  1 9 2 2 5 7"
    letter by letter -- roughly 20-30 phantom words per file. That inflated
    both our duration and our word count and corrupted every VIN duration
    comparison ([[reference_vin_duration_test_inconclusive]]). The user
    caught it by reading the process command line in System Informer, not
    from any metric.

    **Always eyeball the first ~120 characters of what you are about to
    synthesise.** No metric downstream will tell you the input was wrong.
    """
    # Envelope first, by the tool that owns it. strip_envelope() removes the
    # sequence number, WMO heading, AWIPS PIL, UGC, VTEC, issuance timestamp,
    # $$/NNNN, the title block and the zone/county NAME lists -- and its
    # NWS_HEADER_RE carries the guard the old anchor lacked, `(?!.*\bHAS\b)`,
    # so it deletes the bare "NATIONAL WEATHER SERVICE WAKEFIELD VA" office
    # line while SPARING "THE NATIONAL WEATHER SERVICE IN MELBOURNE HAS ISSUED
    # A TORNADO WARNING", which is spoken.
    #
    # office/nnn are NOT passed. That disables the opener pass on purpose:
    # openers are per office AND per product, exist for only 8 cells, and were
    # transcribed by ear. Injecting one into measurement input would add text
    # no product contains. The consequence is that our text is short by an
    # opener where the office used one, and that is a stated gap rather than a
    # guess.
    body, _dropped = _strip_envelope(raw)

    # Warning-product trailers, which are not envelope.
    t = TRAILERS.search(body)
    if t:
        body = body[:t.start()]
    # Forecaster initials alone on a line, e.g. "JP/MB".
    body = re.sub(r"^[A-Z]{1,3}/[A-Z]{1,3}\s*$", " ", body, flags=re.M)
    # The header phrase only -- the section CONTENT is broadcast.
    body = re.sub(r"PRECAUTIONARY/PREPAREDNESS ACTIONS\.{0,3}", " ", body)
    # Bullet markers are layout, not speech. Left in, the FE would voice them.
    body = re.sub(r"(?<![\w])\*(?![\w])", " ", body)
    return re.sub(r"\s+", " ", body).strip()


# ------------------------------------------- empirically derived rules ----
TZ = {"EST": "EASTERN STANDARD TIME", "EDT": "EASTERN DAYLIGHT TIME",
      "CST": "CENTRAL STANDARD TIME", "CDT": "CENTRAL DAYLIGHT TIME",
      "MST": "MOUNTAIN STANDARD TIME", "MDT": "MOUNTAIN DAYLIGHT TIME",
      "PST": "PACIFIC STANDARD TIME", "PDT": "PACIFIC DAYLIGHT TIME",
      "AST": "ATLANTIC STANDARD TIME", "AKST": "ALASKA STANDARD TIME",
      "AKDT": "ALASKA DAYLIGHT TIME", "HST": "HAWAII STANDARD TIME"}

# 41 WFOs say "miles per hour", 8 say "miles an hour". Our FE already expands
# MPH to "miles per hour", which IS the majority form, so MPH is left ALONE
# by default and only rewritten for offices known to use the minority form.
MPH_AN_HOUR_WFOS = set()          # populate per office when evidence exists


def derived(text, wfo=None):
    """Apply the rules DERIVED from 220 verified pairs.

    See [[reference_crs_rules_derived_empirically]]. Without these our synth
    text is systematically short: `EDT` reaches the FE unexpanded and is
    spoken "ee dee tee" where the broadcast says "eastern daylight time".
    That deficit was being misread as evidence about the ENGINE.
    """
    applied = []

    def note(name, n):
        if n:
            applied.append((name, n))

    # IBW tags. Restructures, not word swaps -- do these before the rest.
    text, n = re.subn(r"\bHAZARD\s*\.{2,}\s*", "EXPECTED HAZARDS INCLUDE. ",
                      text, flags=re.I)
    note("ibw_hazard", n)
    text, n = re.subn(r"\bSOURCE\s*\.{2,}\s*([^.]{1,60})\.",
                      lambda m: f"THIS IS A {m.group(1).strip()} THREAT.",
                      text, flags=re.I)
    note("ibw_source", n)
    text, n = re.subn(r"\bIMPACT\s*\.{2,}\s*",
                      "THE FOLLOWING IMPACTS ARE EXPECTED. ", text, flags=re.I)
    note("ibw_impact", n)

    for k, v in TZ.items():
        text, n = re.subn(rf"(?<![A-Z]){k}(?![A-Z])", v, text)
        note(f"tz_{k}", n)

    # Digit-preceded ONLY. Bare \bNM\b also eats the STATE abbreviation, so
    # "National Weather Service Albuquerque NM" became "...Albuquerque
    # NAUTICAL MILES". Measured over the recovered corpus: 797 of 798 `NM`
    # are digit-preceded and genuinely nautical miles ("OUT 20 NM"), and the
    # single exception was the state. This makes it 797/797 with no misses.
    text, n = re.subn(r"(\d\s*)NM\b", r"\1NAUTICAL MILES", text)
    note("nm", n)
    text, n = re.subn(r"\bSIZE\b(?=\s+HAIL)", "SIZED", text, flags=re.I)
    note("size_sized", n)

    if wfo in MPH_AN_HOUR_WFOS:
        text, n = re.subn(r"\bMPH\b", "MILES AN HOUR", text, flags=re.I)
        note("mph_an_hour", n)

    return re.sub(r"\s+", " ", text).strip(), applied


def crs_input(raw, wfo=None):
    """Full pipeline: raw product -> what CRS handed Speechify."""
    body = broadcast_body(raw)
    body, _v = apply(body)
    body, _d = derived(body, wfo)
    return body
