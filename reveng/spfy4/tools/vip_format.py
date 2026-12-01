"""PRODUCT text -> VIP text: what CRS actually hands the synthesiser.

WHY THIS EXISTS
---------------
Prosodic comparison against S4 needs our engines to speak what S4's engine was
GIVEN. There are three text layers and only one qualifies
(`feedback_crs_text_layers`):

    .product.txt   the NWS product as issued        "UNTIL 400 AM EST ... AT 50 MPH"
    .vip.txt       what CRS handed the engine       "UNTIL 4:00 Ay em EST ... 50 miles-an-hour"
    .crs.txt       a Whisper guess AT THE AUDIO     inadmissible -- circular

Verified VIP text exists for exactly ONE reference on this machine, so every
matched-text measurement has been stuck at n = 1. `data/wayback_formatted`
holds raw PRODUCT text for ~96 more. This converts one into the other.

⚠ `crs_format.py` is the sibling of this file and runs the OPPOSITE direction
(ASR -> CRS, i.e. repairing Whisper). Its rule-table shape and its ASK/flag-only
convention are reused here; its engine-specific numbers are not.

THE RULES ARE DERIVED FROM THE ONE KNOWN PAIR, NOT INVENTED
-----------------------------------------------------------
Diffing `NWS_Warning.product.txt` against `NWS_Warning.vip.txt` gives five
changes in 800 characters, of three kinds. Everything else -- the `...` phrase
markup, the capitalisation, the place names, `EST`, `10 MILES` -- is
byte-identical. So CRS's rulebook is narrow, and each rule exists because the
front end would otherwise mispronounce the token:

    400 AM   -> 4:00 Ay em      "400" alone reads as "four hundred"
    AM       -> Ay em           "AM" alone reads as the verb
    50 MPH   -> 50 miles-an-hour  letters, and the hyphens bind it as one word

⚠ Rules marked UNVALIDATED were not exercised by the one known pair. They are
extrapolations of a validated rule to its obvious sibling (PM from AM) and are
reported separately by `--selftest` so nothing silently rests on them.

USAGE
    python vip_format.py --selftest              # MUST be byte-exact
    python vip_format.py --stem NWS_Warning
    python vip_format.py --in prod.txt --out vip.txt
"""
import argparse
import re
import sys
from pathlib import Path

def _resolve_refs():
    """First location that actually holds the references.

    /home/wags/ctmp gets wiped, and when it does a hardcoded path turns --selftest
    into "need /home/wags/ctmp/extra_refs/NWS_Warning.product.txt" -- which reads
    like the reference is gone when it is merely somewhere else. The backup
    under /home/wags/ctmp/nomorekillmyvibe/ survives those wipes, so search it too
    rather than making the user restore by hand.

    Override with SPFY4_REFS to point anywhere else.
    """
    import os
    cands = []
    env = os.environ.get("SPFY4_REFS")
    if env:
        cands.append(Path(env))
    cands += [
        Path(__file__).resolve().parent.parent / "data" / "extra_refs",
        Path(r"/home/wags/ctmp/extra_refs"),
        Path(r"/home/wags/ctmp/nomorekillmyvibe/extra_refs"),
    ]
    for d in cands:
        if (d / "NWS_Warning.product.txt").is_file():
            return d
    return cands[1]      # for the error message; nothing here anyway


REFS = _resolve_refs()

# (name, status, pattern, replacement, why)
#   VALIDATED   -- exercised by the known (product, VIP) pair and byte-exact
#   UNVALIDATED -- the obvious sibling of a validated rule, never observed
#   FLAG        -- detect only, never rewrite; a human decides
RULES = [
    ("time_colon", "VALIDATED",
     re.compile(r"\b(\d{1,2})(\d{2})(?=\s+(?:AM|PM)\b)"), r"\1:\2",
     "a bare HHMM reads as a cardinal ('400' -> 'four hundred'); the colon "
     "makes it a time"),
    ("am_expand", "VALIDATED",
     re.compile(r"\bAM\b"), "Ay em",
     "'AM' reads as the verb; CRS spells the letter names"),
    ("pm_expand", "UNVALIDATED",
     re.compile(r"\bPM\b"), "Pee em",
     "sibling of am_expand -- the known pair contains no PM time"),
    ("mph_expand", "VALIDATED",
     re.compile(r"\bMPH\b"), "miles-an-hour",
     "letters; the hyphens bind it into one lexical item"),
    ("unit_expand", "ATTESTED",
     re.compile(r"\b(\d+)(\s+)(KTS?|FT|IN|MI|NM|PCT)\b"), lambda m: _unit(m),
     "a unit abbreviation is ALWAYS expanded, never truncated -- '10 KT' is "
     "spoken 'ten knots'. Same shape as the validated mph rule: the digits "
     "stay, the abbreviation becomes a word"),
]

# ⚠ The number keeps its digits (as `50 miles-an-hour` does); only the
# abbreviation is spelled out. Singular at exactly 1 is grammar, not evidence.
_UNIT_WORD = {"KT": "knot", "KTS": "knot", "FT": "foot", "IN": "inch",
              "MI": "mile", "NM": "nautical mile", "PCT": "percent"}
_UNIT_PLURAL = {"foot": "feet", "inch": "inches", "knot": "knots",
                "mile": "miles", "nautical mile": "nautical miles"}


def _unit(m):
    num, gap, abbr = m.group(1), m.group(2), m.group(3)
    word = _UNIT_WORD[abbr]
    if num != "1" and word != "percent":
        word = _UNIT_PLURAL[word]
    return f"{num}{gap}{word}"

# Detect-only: tokens a front end is likely to mangle, for which the known pair
# gives NO evidence either way. Never rewritten -- see feedback_crs_text_layers.
FLAGS = [
    # ✔ NOT flagged, deliberately:
    #   timezones  -- EST passed through VERBATIM in the known pair, so the
    #                 others do too; that is evidence, not inference.
    #   decimals   -- '0.27' / '17.55' are read "zero point two seven" /
    #                 "seventeen point five five" as-is, so CRS has no reason
    #                 to rewrite them. Confirmed by the user.
    #   units      -- now handled by unit_expand above, not flagged.
    ("ordinal_date", re.compile(r"\b\d{1,2}(?:ST|ND|RD|TH)\b"),
     "an ordinal with no observed VIP form"),
]


def to_vip(text):
    """-> (vip_text, [(rule, n_hits)], [(flag, sample)])"""
    applied, out = [], text
    for name, status, pat, repl, _why in RULES:
        out, n = pat.subn(repl, out)
        if n:
            applied.append((name, status, n))
    flagged = []
    for name, pat, _why in FLAGS:
        m = pat.findall(out)
        if m:
            flagged.append((name, sorted(set(m))[:6]))
    return out, applied, flagged


# --------------------------------------------------------------------------
# Envelope stripping: IEM AFOS text -> PRODUCT text.
#
# A PRE-step to the rules above, not part of them. `data/wayback_formatted`
# arrived already envelope-free, so to_vip() never had to deal with this --
# but text pulled straight from IEM is the full transmission: WMO heading,
# AFOS pil, UGC zone codes, VTEC, segment terminators, and the issuance
# timestamp repeated per segment. None of that was ever spoken; the FE
# verbalises a UGC line as "L E Z 1 4 2".
#
# ⚠ Two of these MUST be positional, not matched anywhere. `^[A-Z]{6}$` also
# matches the word NORMAL and `^\d{3,4}$` the year 2008, both of which occur
# inside climate tables -- matching them globally silently deletes forecast
# content.
# --------------------------------------------------------------------------

ENVELOPE = [
    ("wmo", re.compile(r"^[A-Z]{4}\d{2}\s+[A-Z]{4}\s+\d{6}(\s+[A-Z]{3})?$"),
     "WMO abbreviated heading, e.g. 'FZUS51 KCLE 120140'"),
    # Anchored on a real UGC token (2 letters + Z/C + 3 digits) so a county
    # NAME list cannot match: ARMSTRONG-BEAVER-... fails at the third char.
    # The optional trailing \d{6}- is the purge time, absent on continuation
    # lines -- ARZ008-009-...-058-MOZ113-115- has several state prefixes and
    # no purge time, and the old pattern let it straight through.
    ("ugc", re.compile(r"^[A-Z]{2}[ZC]\d{3}(?:[->]\d{3}|-[A-Z]{2}[ZC]\d{3})*"
                       r"-(?:\d{6}-)?$"),
     "UGC zone/county code line, e.g. 'LEZ142>146-120815-'"),
    ("vtec", re.compile(r"^/[OTEX]\.[A-Z]{3}\.[A-Z]{4}\.[A-Z]{2}\.[A-Z]\."
                        r"\d{4}\.\S*/$"),
     "VTEC string -- machine metadata, never spoken"),
    # re.I for the same mixed-case reason as NWS_HEADER_RE: post-2016 products
    # write "320 PM MDT Thu Apr 9 2020". Safe to loosen because the shape is
    # highly specific -- a time, AM/PM, a timezone, a weekday, a month, a day
    # and a 4-digit year, anchored to the whole line. Prose does not do that.
    ("stamp", re.compile(r"^\d{1,4}\s+(AM|PM)\s+[A-Z]{2,4}\s+[A-Z]{3}\s+"
                         r"[A-Z]{3}\s+\d{1,2}\s+\d{4}$", re.I),
     "issuance timestamp, e.g. '940 PM EDT SAT APR 11 2015'"),
    ("term", re.compile(r"^\$\$$"), "segment terminator"),
    ("nnnn", re.compile(r"^NNNN$"), "end-of-product marker"),
]
SEQ_RE = re.compile(r"^\d{3,4}$")        # first non-empty line ONLY
PIL_LINE_RE = re.compile(r"^[A-Z]{6}$")  # immediately after the WMO line ONLY

# Marks where a line was removed, so the tidy-up below can tell a gap it
# created from a blank line the product always had.
GAP = object()

# The product's title block -- a product name then "NATIONAL WEATHER SERVICE
# <city> <state>" -- is NOT spoken. Confirmed by ear on iln CLEBRTILN, whose
# broadcast opens "NOW LOOKING AT THE WEATHER PATTERNS AFFECTING THE LOWER
# GREAT LAKES AND OHIO VALLEY REGION." and then goes straight into the body
# ("A COLD FRONT WILL PUSH ACROSS THE AREA..."), skipping "BROADCAST TEXT /
# NATIONAL WEATHER SERVICE WILMINGTON OH" entirely. The office's OPENER takes
# the block's place; openers are per office AND per product and cannot be
# derived from the product, so they are not synthesised here.
#
# ⚠ Anchored to a standalone line in the first few, because the same words
# appear mid-sentence in text that IS spoken: NWS_Warning opens "THE NATIONAL
# WEATHER SERVICE IN MELBOURNE HAS ISSUED A TORNADO WARNING FOR...". Matching
# that would gut the one reference we can verify against -- selftest arm 5.
# re.I because NWS switched products to MIXED CASE around 2016: the all-caps
# pattern left "National Weather Service Albuquerque NM" standing as spoken
# text in 4 of 967 products (2017, 2020, 2021, 2024 -- all past ERA_HI, so
# this was never a CRS-era defect). The `HAS` guard is case-insensitive too
# now, which is what we want: "...Service in Melbourne has issued..." must
# survive in either casing.
NWS_HEADER_RE = re.compile(r"^NATIONAL WEATHER SERVICE\b(?!.*\bHAS\b).*$",
                           re.I)
HEADER_SCAN_LINES = 4


# A zone / county NAME list: all-caps place names joined by hyphens, ending in
# one. Not spoken -- confirmed on ama, jax and meg corrections. Distinct from
# the UGC CODE line, which is stripped as envelope.
#
# ⚠ Where an opener TEMPLATE exists for the office+product, this line is not
# deleted but RELOCATED into the opener ("...OUT 60 NAUTICAL MILES-" becomes
# "THE MARINE FORECAST FROM ...OUT 60 NAUTICAL MILES FOLLOWS..."), so the
# opener pass runs first and consumes it.
#
# Requires no sentence punctuation and at least one hyphen, so forecast prose
# never matches: real body lines carry '.', ',' or lower case.
NAMELIST_RE = re.compile(r"^(?=.*-)[A-Z0-9][A-Z0-9 /'>().]*(?:-[A-Z0-9][A-Z0-9 /'>().]*)+-$")

# Forecaster attribution at the very end of a product. POSITIONAL -- only the
# final non-blank line is considered, because a bare all-caps word is also a
# climate-table label (NORMAL) and matching anywhere would delete data.
SIGNATURE_RE = re.compile(r"^(?:[A-Z]{2,4}|[A-Z][A-Z' \-]{2,20})$")
FORECASTER_RE = re.compile(r"^\.?FORECASTER\b.*$")


def _drop_trailing_signature(lines):
    """Drop a forecaster name/initials line at the end of the product."""
    for i in range(len(lines) - 1, -1, -1):
        s = lines[i].strip()
        if not s:
            continue
        if FORECASTER_RE.match(s) or SIGNATURE_RE.match(s):
            return lines[:i] + lines[i + 1:], 1
        return lines, 0
    return lines, 0


def _drop_title_block(lines):
    """Drop the leading title block, up to and including the NWS office line."""
    seen = 0
    for i, line in enumerate(lines):
        if not line.strip():
            continue
        seen += 1
        if NWS_HEADER_RE.match(line.strip()):
            return lines[i + 1:], seen
        if seen >= HEADER_SCAN_LINES:
            break
    return lines, 0


OPENERS_PATH = (Path(__file__).resolve().parent.parent / "data"
                / "crs_openers.json")
_OPENERS_CACHE = {}


def load_openers(path=None):
    """Load the opener table. Customisable: pass a path, or set SPFY4_OPENERS.

    Openers are TESTIMONY, not derivation -- they appear in no layer of the
    product, so they can only come from listening. Keeping them in JSON rather
    than in RULES means adding one needs no code change, and the provenance
    field stays attached to the claim.
    """
    import json
    import os
    p = Path(path or os.environ.get("SPFY4_OPENERS") or OPENERS_PATH)
    key = str(p)
    if key not in _OPENERS_CACHE:
        try:
            _OPENERS_CACHE[key] = json.loads(
                p.read_text(encoding="utf-8")).get("openers", {})
        except (OSError, ValueError):
            _OPENERS_CACHE[key] = {}
    return _OPENERS_CACHE[key]


VOICE_RULES_PATH = (Path(__file__).resolve().parent.parent / "data"
                    / "voice_rules.json")
_VOICE_RULES_CACHE = {}


def load_voice_rules(path=None):
    """Per-voice pronunciation overrides. Pass a path or set SPFY4_VOICE_RULES.

    Same reasoning as load_openers(): these are chosen BY EAR against real
    broadcasts, so they are testimony and live in JSON with their provenance
    attached rather than as literals in code.

    ⚠ NOT a claim about what CRS deployed. `vip_dicta.txt` offers five
    conflicting `cloudy` pronunciations and, being a worksheet with no
    precedence rule and no per-voice mechanism, cannot say which one any office
    shipped. This table says what makes OUR reproduction sound right.
    """
    import json
    import os
    p = Path(path or os.environ.get("SPFY4_VOICE_RULES") or VOICE_RULES_PATH)
    key = str(p)
    if key not in _VOICE_RULES_CACHE:
        try:
            _VOICE_RULES_CACHE[key] = json.loads(
                p.read_text(encoding="utf-8")).get("voices", {})
        except (OSError, ValueError):
            _VOICE_RULES_CACHE[key] = {}
    return _VOICE_RULES_CACHE[key]


def apply_voice_rules(text, voice, rules=None):
    """Rewrite words this voice is known to get wrong. -> (text, {word: count}).

    Whole-word and case-insensitive. Longest target first, so a multi-word
    entry beats a single-word one that is a substring of it.
    """
    if not voice:
        return text, {}
    tbl = (rules if rules is not None else load_voice_rules())
    ent = tbl.get(voice.lower())
    if not ent:
        return text, {}
    hits = {}
    for target in sorted((k for k in ent if not k.startswith("_")),
                         key=len, reverse=True):
        spec = ent[target]
        rep = spec.get("spr") or spec.get("text")
        if not rep:
            continue
        rx = re.compile(r"(?<!\w)" + re.escape(target) + r"(?!\w)", re.I)
        text, n = rx.subn(rep.replace("\\", "\\\\"), text)
        if n:
            hits[target] = n
    return text, hits


def apply_opener(text, office, nnn, openers=None):
    """Prepend the office+product opener. Returns (text, opener_or_None).

    A `template` entry consumes the product's zone line into its {zone} slot
    rather than prepending a fixed string -- that is what the lox/sgx captures
    show, and it is why this runs before name-list deletion.
    """
    if not office or not nnn:
        return text, None
    tbl = (openers if openers is not None else load_openers())
    ent = (tbl.get(office.lower(), {}) or {}).get(nnn.upper())
    if not ent:
        return text, None

    lines = text.split("\n")
    if "template" in ent:
        for i, line in enumerate(lines):
            s = line.strip()
            if s and NAMELIST_RE.match(s):
                zone = s[:-1].strip()
                op = ent["template"].replace("{zone}", zone)
                return "\n".join([op] + lines[:i] + lines[i + 1:]).strip(), op
        return text, None            # no zone line: do NOT invent one
    op = ent.get("text")
    if not op:
        return text, None
    return (op + "\n" + text).strip(), op


def strip_envelope(text, office=None, nnn=None, drop_namelists=True):
    """IEM AFOS product -> PRODUCT text. Returns (text, {rule: count}).

    office/nnn enable the opener pass. Without them the text is stripped but
    no opener is added, which is the right default for material of unknown
    provenance.
    """
    dropped = {}
    out = []
    seen_body = False
    after_wmo = False
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw.rstrip()
        s = line.strip()
        if s and not seen_body and SEQ_RE.match(s):
            dropped["seq"] = dropped.get("seq", 0) + 1
            seen_body = True
            out.append(GAP)
            continue
        if after_wmo and PIL_LINE_RE.match(s):
            dropped["pil"] = dropped.get("pil", 0) + 1
            after_wmo = False
            seen_body = True
            out.append(GAP)
            continue
        hit = next((n for n, rx, _ in ENVELOPE if rx.match(s)), None)
        if hit:
            dropped[hit] = dropped.get(hit, 0) + 1
            after_wmo = (hit == "wmo")
            seen_body = True
            out.append(GAP)
            continue
        if s:
            seen_body = True
            after_wmo = False
        out.append(line)

    # Tidy ONLY the gaps the drops actually opened. Two earlier versions were
    # wrong: collapsing every blank run reformatted products that needed no
    # stripping at all (12 of 38 known-clean references have deliberate double
    # blanks), and gating that on "any drop happened" still flattened a double
    # blank at the top of a file whose only drops were VTEC lines 90 lines
    # below. A run is collapsible only if a removal is inside it.
    body = []
    i = 0
    while i < len(out):
        if out[i] is not GAP and out[i].strip():
            body.append(out[i])
            i += 1
            continue
        j = i
        blanks, gaps = 0, 0
        while j < len(out) and (out[j] is GAP or not out[j].strip()):
            if out[j] is GAP:
                gaps += 1
            else:
                blanks += 1
            j += 1
        if gaps:
            body.extend([""] * min(blanks, 1))
        else:
            body.extend([""] * blanks)
        i = j
    body, n_title = _drop_title_block(body)
    if n_title:
        dropped["title"] = n_title

    body, n_sig = _drop_trailing_signature(body)
    if n_sig:
        dropped["signature"] = n_sig

    out = "\n".join(body).strip()

    # Opener BEFORE name-list deletion: a template consumes the zone line.
    out, opener = apply_opener(out, office, nnn)
    if opener:
        dropped["opener"] = 1

    if drop_namelists:
        keep, n_nl = [], 0
        for line in out.split("\n"):
            s = line.strip()
            if s and NAMELIST_RE.match(s) and s != (opener or "").strip():
                n_nl += 1
                continue
            keep.append(line)
        if n_nl:
            dropped["namelist"] = n_nl
            out = "\n".join(keep).strip()
    return out, dropped


def selftest_envelope():
    """Three arms, each able to fail, over material of KNOWN envelope status.

    A no-op arm is the important one. Checking only that the stripper removes
    things would pass just as happily if it removed forecast text too, so the
    corpora are split by what they are known to contain:

      NO-OP     NWS_Warning.product.txt and the 37 wayback_formatted products
                that contain no envelope token. Any change is a false positive
                eating real content.
      MUST-STRIP the 5 wayback_formatted products carrying VTEC (and nothing
                else) -- exactly those lines go, nothing more.
      FULL      the raw IEM pulls under data/wayback_text, which carry the
                whole transmission. No envelope token may survive, and the
                '.PERIOD...' forecast bodies must.

    Plus idempotence, and the end-to-end: stripping the one validated product
    then running to_vip() must STILL be byte-exact against NWS_Warning.vip.txt.
    """
    data = Path(__file__).resolve().parent.parent / "data"
    fmt = sorted((data / "wayback_formatted").glob("*.txt"))
    raw = sorted((data / "wayback_text").glob("*/*.txt"))

    def has_env(t):
        return any(rx.match(l.strip())
                   for l in t.split("\n") for _n, rx, _d in ENVELOPE)

    clean, dirty = [], []
    for p in fmt:
        (dirty if has_env(p.read_text(encoding="latin-1")) else clean).append(p)

    print("SELFTEST  envelope stripping")
    print(f"  corpora: {len(clean)} clean product, {len(dirty)} product+VTEC, "
          f"{len(raw)} raw IEM")

    fails = []

    def body_survives(src, out):
        """Every non-blank line that is NOT envelope or title must survive.

        Replaces a plain "unchanged" assertion, which stopped being true once
        the title block was recognised as unspoken. This is the stronger
        claim and still fails on over-stripping: the only lines allowed to
        vanish are ones a declared rule classifies.
        """
        lines = [l.strip() for l in
                 src.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
        keep = []
        seen = 0
        title_done = False
        for l in lines:
            if not l:
                continue
            seen += 1
            if any(rx.match(l) for _n, rx, _d in ENVELOPE):
                continue
            # Every DECLARED rule is modelled here. Anything not modelled that
            # still vanishes is an over-strip and must fail -- which is the
            # only reason this arm is worth running.
            if NAMELIST_RE.match(l):
                continue
            if not title_done and seen <= HEADER_SCAN_LINES:
                if NWS_HEADER_RE.match(l):
                    title_done = True
                    keep.clear()          # the block before it goes too
                    continue
                keep.append(l)
                continue
            keep.append(l)
        # the trailing signature, same positional rule the stripper uses
        if keep and (FORECASTER_RE.match(keep[-1])
                     or SIGNATURE_RE.match(keep[-1])):
            keep.pop()
        have = [l.strip() for l in out.split("\n") if l.strip()]
        missing = [l for l in keep if l not in have]
        extra = [l for l in have if l not in keep]
        return missing, extra

    # --- arm 1: nothing but envelope/title may be removed ------------------
    noop_srcs = [("NWS_Warning.product.txt",
                  (REFS / "NWS_Warning.product.txt").read_text(encoding="utf-8"))]
    noop_srcs += [(p.name, p.read_text(encoding="latin-1")) for p in clean]
    changed = []
    for name, t in noop_srcs:
        got, dropped = strip_envelope(t)
        if set(dropped) - {"title", "namelist", "signature"}:
            changed.append((name, f"unexpected drops {dropped}"))
            continue
        missing, extra = body_survives(t, got)
        if missing or extra:
            changed.append((name, f"missing {missing[:2]} extra {extra[:2]}"))
    print(f"  arm 1 body intact  {len(noop_srcs) - len(changed)}/"
          f"{len(noop_srcs)}")
    for name, d in changed[:5]:
        print(f"    ** {name}: {d}")
    if changed:
        fails.append("no-op arm")

    # --- arm 2: VTEC + title, exact counts, body intact -------------------
    bad = []
    for p in dirty:
        t = p.read_text(encoding="latin-1")
        got, dropped = strip_envelope(t)
        want_vtec = sum(1 for l in t.split("\n")
                        if ENVELOPE[2][1].match(l.strip()))
        if (set(dropped) - {"vtec", "title", "namelist", "signature"}
                or dropped.get("vtec") != want_vtec):
            bad.append((p.name, dropped, want_vtec))
            continue
        missing, extra = body_survives(t, got)
        if missing or extra:
            bad.append((p.name, f"missing {missing[:2]} extra {extra[:2]}", ""))
    print(f"  arm 2 VTEC-only    {len(dirty) - len(bad)}/{len(dirty)} exact")
    for b in bad[:5]:
        print(f"    ** {b}")
    if bad:
        fails.append("vtec arm")

    # --- arm 3: full envelope removed, body survives ----------------------
    survived, lost_body = [], []
    for p in raw:
        t = p.read_text(encoding="latin-1")
        got, _d = strip_envelope(t)
        if has_env(got) or (got.split("\n") and SEQ_RE.match(got.split("\n")[0].strip())):
            survived.append(p.name)
        # '.FORECASTER CHESNEAU. OCEAN FORECAST BRANCH.' also starts with a
        # dot but is a DECLARED drop, so it is not forecast body and must not
        # be counted as one.
        def _body(x):
            return sum(1 for l in x.split("\n")
                       if l.lstrip().startswith(".")
                       and not FORECASTER_RE.match(l.strip()))
        before, after = _body(t), _body(got)
        if before and after < before:
            lost_body.append((p.name, before, after))
    print(f"  arm 3 raw IEM      {len(raw) - len(survived) - len(lost_body)}/"
          f"{len(raw)} clean")
    for n in survived[:5]:
        print(f"    ** envelope survived: {n}")
    for n, b, a in lost_body[:5]:
        print(f"    ** body lines lost: {n} {b} -> {a}")
    if survived or lost_body:
        fails.append("raw arm")

    # --- arm 4: idempotent -------------------------------------------------
    non_idem = []
    for p in raw[:60]:
        once, _ = strip_envelope(p.read_text(encoding="latin-1"))
        twice, _ = strip_envelope(once)
        if once != twice:
            non_idem.append(p.name)
    print(f"  arm 4 idempotent   {60 - len(non_idem)}/{min(60, len(raw))}")
    if non_idem:
        fails.append("idempotence")

    # --- arm 5: does the pre-step break the validated pair? ---------------
    prod = (REFS / "NWS_Warning.product.txt").read_text(encoding="utf-8").strip()
    want = (REFS / "NWS_Warning.vip.txt").read_text(encoding="utf-8").strip()
    stripped, _d = strip_envelope(prod)
    got, _a, _f = to_vip(stripped)
    chained = got == want
    print(f"  arm 5 chained to_vip(strip_envelope(product)) BYTE-EXACT: "
          f"{chained}")
    if not chained:
        fails.append("chained")

    print(f"\n  {'PASS' if not fails else 'FAIL: ' + ', '.join(fails)}")
    print("  ⚠ arms 1-2 test against material whose envelope status is KNOWN;")
    print("    arm 3 cannot check byte-exactness because no raw/formatted pair")
    print("    on disk is the same issuance. Segment MERGING is not attempted.")
    return 0 if not fails else 1


def selftest():
    prod = REFS / "NWS_Warning.product.txt"
    vip = REFS / "NWS_Warning.vip.txt"
    if not (prod.exists() and vip.exists()):
        raise SystemExit(f"need {prod} and {vip}")
    src = prod.read_text(encoding="utf-8").strip()
    want = vip.read_text(encoding="utf-8").strip()
    got, applied, flagged = to_vip(src)
    ok = got == want
    print("SELFTEST  product -> VIP on NWS_Warning")
    print(f"  rules fired: " + ", ".join(f"{n}[{s}]x{k}"
                                         for n, s, k in applied))
    print(f"  BYTE-EXACT: {ok}")
    if not ok:
        import difflib
        for line in list(difflib.unified_diff(
                want.split(), got.split(), "VIP", "OURS", n=2, lineterm=""))[:24]:
            print("   " + line)
    fired = {n for n, _s, _k in applied}
    unval = [n for n, s, _p, _r, _w in RULES if s == "UNVALIDATED"]
    never = [n for n, s, _p, _r, _w in RULES if n not in fired]
    print(f"  UNVALIDATED rules (never observed in any pair): {unval}")
    print(f"  rules not exercised by this pair: {never}")
    if flagged:
        print(f"  flags raised: {flagged}")
    print("\n  ⚠ one pair is one pair. This proves the rules REPRODUCE the "
          "only\n    known CRS output; it does not prove they generalise.")
    return 0 if ok else 1


def sweep(root):
    """Convert every product text under `root` and report what is covered.

    The point is not to produce VIP text silently -- it is to say how many
    references can be converted with rules that were VALIDATED, and which need
    a human because they contain a construct the one known pair never showed.
    """
    files = sorted(Path(root).glob("*.txt"))
    clean, needs = [], []
    hits, flags = {}, {}
    for f in files:
        _out, applied, flagged = to_vip(
            f.read_text(encoding="utf-8", errors="replace"))
        for n, s, k in applied:
            hits[n] = hits.get(n, 0) + k
            if s != "VALIDATED":
                flags.setdefault(f.name, []).append(f"rule:{n}")
        for n, sample in flagged:
            flags.setdefault(f.name, []).append(f"{n}={sample}")
        (needs if f.name in flags else clean).append(f.name)
    print(f"{len(files)} product texts under {root}")
    print(f"  rule hits: " + ", ".join(f"{k} x{v}" for k, v in
                                       sorted(hits.items())))
    print(f"  convertible with VALIDATED rules only: {len(clean)}")
    print(f"  need a human first: {len(needs)}")
    for name in needs[:12]:
        print(f"    {name}: {'; '.join(sorted(set(flags[name])))[:90]}")
    print("\n  ⚠ 'convertible' means no rule fired outside the validated set "
          "and\n    no flagged construct appeared. It is NOT proof the output "
          "is what\n    CRS would have produced -- only one pair has ever "
          "shown that.")
    return 0


def eyeball(root, per_rule=8):
    """Print before -> after for every rule the one known pair could NOT
    validate, drawn from the real corpus, so a human can rule on them."""
    files = sorted(Path(root).glob("*.txt"))
    for name, status, pat, repl, why in RULES:
        if status == "VALIDATED":
            continue
        print(f"\n=== {name}  [{status}]\n    {why}")
        shown = 0
        for f in files:
            if shown >= per_rule:
                break
            t = f.read_text(encoding="utf-8", errors="replace")
            for m in pat.finditer(t):
                if shown >= per_rule:
                    break
                a, b = max(0, m.start() - 26), min(len(t), m.end() + 22)
                before = " ".join(t[a:b].split())
                after = " ".join(
                    (t[a:m.start()] + pat.sub(repl, m.group(0)) +
                     t[m.end():b]).split())
                print(f"    {f.name[:18]:<18s} {before}")
                print(f"    {'':<18s} -> {after}")
                shown += 1
    print("\n⚠ these are the ONLY rules not byte-verified against a real "
          "(product, VIP)\n  pair. Everything else reproduces the known "
          "output exactly.")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--eyeball", metavar="DIR",
                    help="show before/after for the unvalidated rules only")
    ap.add_argument("--sweep", metavar="DIR",
                    help="convert every *.txt under DIR and report coverage")
    ap.add_argument("--stem", help=f"a stem under {REFS}")
    ap.add_argument("--in", dest="src")
    ap.add_argument("--out", dest="dst")
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    if a.selftest:
        rc = selftest()
        print()
        return selftest_envelope() or rc
    if a.sweep:
        return sweep(a.sweep)
    if a.eyeball:
        return eyeball(a.eyeball)
    if a.stem:
        a.src = a.src or str(REFS / f"{a.stem}.product.txt")
        a.dst = a.dst or str(REFS / f"{a.stem}.vip.derived.txt")
    if not a.src:
        raise SystemExit("give --selftest, --stem, or --in/--out")

    text = Path(a.src).read_text(encoding="utf-8").strip()
    out, applied, flagged = to_vip(text)
    for name, status, n in applied:
        print(f"  {name:<14s} {status:<12s} x{n}")
    for name, sample in flagged:
        why = next(w for n, _p, w in FLAGS if n == name)
        print(f"  ⚠ FLAG {name}: {sample} -- {why}")
    if a.dst:
        Path(a.dst).write_text(out + "\n", encoding="utf-8")
        print(f"  -> {a.dst}")
    else:
        print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
