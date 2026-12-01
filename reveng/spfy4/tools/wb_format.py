"""Format the 114 IEM-verified Wayback products toward what CRS spoke.

GROUND RULE THIS SERVES: only these 114 Tom recordings have an authoritative
text archive, so only these can be SYNTHESISED. Everything else would need ASR,
and Whisper is not good enough to measure against
([[reference_crs_markup_is_duration]], [[reference_wayback_text_recovery]]).

STAGE 1 (here, unambiguous): strip the AFOS envelope and split segments.
The envelope is machine markup that was never spoken and is identifiable
without judgement:

    000 / WMO header (FPUS54 KAMA 042030) / AWIPS PIL line
    MND header block (product title, office, timestamp)
    UGC zone lines (OKZ001-051330-) and zone-name lines
    $$ segment terminators

STAGE 2 (NOT here, needs decisions): which segment, and which subset of it.
Measured over the 114: **90 have audio matching ONE segment, 10 the whole
product, 14 neither.** A ZFP carries a median of 15 zone segments and the
audio is one of them, and the filename gives only office+PIL -- there is
nothing in it naming the zone. CLI implies ~76 spoken chars/sec against a
~15 chars/sec ruler, i.e. only about a fifth of it is spoken at all.

⚠ AND THE RULE TABLE DOES NOT COVER THIS MATERIAL. `crs_format.RULES` was
derived from WARNINGS (SVR/TOR-style). **The 114 contain no warnings at all**
-- 68 ZFP, 20 CWF, 9 CLI, 7 HWO, 3 RWS, 3 OFF, 2 NSH, 2 SRF. So a clean audit
here means "the warning rules found nothing to complain about", NOT "this text
is right". Zone-forecast constructs (`...` breaks, `.TONIGHT...` labels, `50S`,
`PERCENT`, per-office `MPH`) are exactly what needs new rules.

    python wb_format.py               # audit
    python wb_format.py --dump <stem> # show one stripped product
"""
import argparse
import collections
import json
import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import crs_format                                           # noqa: E402

DATA = Path(__file__).resolve().parent.parent / "data"
OUT = DATA / "wayback_formatted"

WMO_RE = re.compile(r"^\s*\d{3}\s*$|^[A-Z]{4}\d{2} K[A-Z]{3} \d{6}",
                    re.M)
UGC_RE = re.compile(r"^[A-Z]{2}[ZC]\d{3}[->\d\-A-Z]*-\s*$", re.M)
TIME_RE = re.compile(r"^\d{3,4} [AP]M [A-Z]{2,4} \w{3} \w{3} +\d{1,2} "
                     r"\d{4}\s*$", re.M)
BODY_RE = re.compile(r"^\.[A-Z]")
# Machine-readable markup CRS never speaks. Added 2026-08-07 after a VTEC
# hurricane code (`/O.ROU.KMFL.MA.F.0000.000000T0000Z/`) was found in text we
# had handed the engine.
VTEC_RE = re.compile(r"/[OTEX]\.[A-Z]{3}\.[A-Z]{4}\.[A-Z]{2}\.[A-Z]\.\d{4}\."
                     r"|/\d{5}\.\d\.[A-Z]{2}\.\d{6}T\d{4}Z")
URL_RE = re.compile(r"\bHTTPS?://|\bWWW\.[A-Z0-9]", re.I)
EXPIRY_RE = re.compile(r"^\s*(\d{6}T\d{4}Z|\d{6}-\d{4}-)")
SECTION_RE = re.compile(r"^\s*(&&|\$\$)\s*$")
# MND header: product title line and the issuing-office line. Both sit above
# the first zone in segment 0 and are print furniture, not speech.
MND_RE = re.compile(r"^(NATIONAL WEATHER SERVICE\b|[A-Z][A-Z /]*(FORECASTS?|"
                    r"OUTLOOK|PRODUCT|STATEMENT|SUMMARY)\b)")


def load_114():
    """-> [{office, stem, pil, raw, digest, audio, secs}]

    ⚠ JOIN ON THE DIGEST, NOT THE BASENAME. A Wayback digest identifies one
    capture, so `files.path` for a `texts.digest` IS that text's audio. An
    earlier version matched by basename instead, which silently paired many
    products with a DIFFERENT capture of the same product: median duration
    error 0.00 s (so it looked fine) but p10/p90 of -25.5/+23.5 s and
    **58 of 82 files off by more than a second** -- the same size as the
    effect the header test measures.

    `secs` is measured from the file itself, not carried over from
    `wb_triage.json`, for the same reason.
    """
    c = sqlite3.connect(DATA / "wayback.sqlite")
    tri = json.load(open(DATA / "wb_triage.json", encoding="utf-8"))
    tom_paths = {os.path.normcase(x["path"]) for x in tri
                 if x["klass"] == "tom"}
    fpath = dict(c.execute("select digest,path from files"))
    cache_p = DATA / "wb_durations.json"
    cache = {}
    if cache_p.exists():
        cache = json.loads(cache_p.read_text(encoding="utf-8"))
    rows, dirty = [], False
    for d, off, stem, pil, st, path in c.execute(
            "select digest,office,stem,pil,status,path from texts"):
        if st != "ok":
            continue
        ap = fpath.get(d)
        if not ap or not Path(ap).exists():
            continue
        if os.path.normcase(ap) not in tom_paths:
            continue                       # Donna / non-Tom / not triaged
        try:
            raw = Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        secs = cache.get(d)
        if secs is None:
            secs = _probe(ap)
            if secs is None:
                continue
            cache[d] = secs
            dirty = True
        rows.append({"office": off, "stem": stem, "pil": pil, "raw": raw,
                     "digest": d, "audio": ap, "secs": secs})
    if dirty:
        cache_p.write_text(json.dumps(cache), encoding="utf-8")
    return rows


def _probe(p):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                        "format=duration", "-of", "csv=p=0", str(p)],
                       capture_output=True, text=True, check=False)
    try:
        return float((r.stdout or "").strip())
    except ValueError:
        return None


def classify(seg):
    """Keep only what CRS spoke, line by line. -> [line]

    ⭐ MEASURED, NOT ASSUMED (`header_test.py`, 55 zone-resolved segments,
    duration residual vs the real audio):

        body only            +2.85 s  (our render too SHORT)
        + zone names         +0.20 s  <- correct, 74.5% within 2 s
        + city list          -2.81 s  (too long)
        + timestamp          -6.40 s
        + UPDATE flag        -6.41 s

    So the ZONE NAME is spoken and the city list, timestamp and flag are not.
    An earlier version of this function stripped zone names on my judgement
    and was wrong by 2.85 s per segment.

    ⚠ Do NOT latch a `seen_body` flag on the first non-empty line: segment 0
    carries the product's MND header block, which would then keep every
    non-spoken line after it. Classify each line on its own merits until the
    body starts.
    """
    keep, in_body, in_cities = [], False, False
    for ln in seg.splitlines():
        t = ln.strip()
        # ⚠ THESE MUST BE CHECKED BEFORE `in_body`. Setting in_body at the
        # first `.PERIOD` line used to keep EVERY later line unconditionally,
        # so trailers were spoken aloud; and the final `keep` below is a
        # catch-all, so an unrecognised line was assumed to be a zone name.
        # User caught a VTEC hurricane code being read out (2026-08-07).
        if SECTION_RE.match(t):        # '&&' ends the spoken body
            in_body = False
            in_cities = False
            break
        if VTEC_RE.search(t) or URL_RE.search(t) or EXPIRY_RE.match(t):
            continue
        if in_body:
            keep.append(ln)
            continue
        if not t:
            in_cities = False
            continue
        if BODY_RE.match(t):                      # '.TONIGHT...' -> body
            in_body = True
            keep.append(ln)
            continue
        if t.startswith("INCLUDING"):             # city list, not spoken
            in_cities = True
            continue
        if in_cities:                             # its continuation lines
            continue
        if re.fullmatch(r"[A-Z]{6,9}", t):        # AWIPS PIL, e.g. ZFPAMA
            continue
        if UGC_RE.match(t + "\n") or TIME_RE.match(t + "\n"):
            continue
        if MND_RE.match(t):                       # product title / office
            continue
        if re.fullmatch(r"[A-Z][A-Z ]{2,20}", t) and not t.endswith("-"):
            continue                              # UPDATE / CORRECTED / ...
        keep.append(ln)                           # zone-name lines land here
    return keep


_CARRIER = None


def carrier_for(office, pil):
    """Per-office carrier phrase, or None to fall back to PREAMBLE.

    ⚠ `PREAMBLE` below is GLOBAL, and that is now known to be wrong for most
    offices: "The forecast for {area} follows." is LOX wording. rah says "Here
    is the latest National Weather Service forecast for ...", riw/rlx "Now, for
    the official ...", and akq speaks NO zone name at all
    ([[reference_carrier_phrase_is_per_office]]).

    Templates are derived by `preamble_from_asr.py` from the cached ASR
    transcripts. Missing file or missing office -> PREAMBLE, so every existing
    caller keeps its current behaviour.
    """
    global _CARRIER
    if _CARRIER is None:
        p = DATA / "carrier_phrases_asr.json"
        try:
            _CARRIER = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _CARRIER = {}
    e = _CARRIER.get(f"{(office or '').lower()}:{(pil or '')[:3].upper()}")
    return e["template"] if e else None


PREAMBLE = {
    # product class -> template. {area} is the zone/area name.
    # Ear-transcribed 2026-08-07; see reference_wayback_114_usable_state.
    # ⚠ GLOBAL fallback only -- prefer carrier_for(office, pil).
    "ZFP": "The forecast for {area} follows.",
    "NSH": "Here is the near-shore marine forecast for {area}.",
    "RWS": "And now the regional weather summary.",
    "SRF": "The surf zone forecast.",
    "OFF": "Forecast for {area}.",
    # ⏳ HWO is PER-OFFICE and deliberately left out: AMA says "Now here is
    # the hazardous weather outlook for ...", IWX and MEG say "This hazardous
    # weather outlook is for ..." (the product's own line). Treated as
    # UNKNOWN per user instruction -- derive per office, do not generalise.
}


def parse_segment(seg):
    """Split one `$$` segment into its parts.

    ⚠ ZONE NAMES ARE `-`-DELIMITED TOKENS, NOT ONE PER LINE. They wrap:

        CUYAMA VALLEY-SAN LUIS OBISPO COUNTY INTERIOR VALLEYS-
        SANTA YNEZ VALLEY-

    Treating each LINE as one name produced
    `"The forecast for CUYAMA VALLEY-SAN LUIS OBISPO COUNTY INTERIOR
    VALLEYS- follows"` -- two names glued together with the delimiter left in.
    Join the block with no separator (lines already end in `-`), then split.

    -> dict(codes, names, incl, time, flag, body)
    """
    codes, name_lines, incl, tstamp, flag, body = [], [], [], [], [], []
    state = "head"
    for ln in seg.splitlines():
        t = ln.strip()
        # ⚠ SAME BUG AS classify(), AND THIS IS THE PATH THAT ACTUALLY RUNS.
        # `segment_to_speechify()` calls parse_segment(), NOT classify(), so
        # fixing classify alone left the leak in place (verified: the scan was
        # unchanged after that patch). Once state=="body" every later line was
        # appended unconditionally, and nothing ever dropped machine markup.
        if SECTION_RE.match(t):          # '&&' ends the spoken body
            break
        if VTEC_RE.search(t) or URL_RE.search(t) or EXPIRY_RE.match(t):
            continue
        if state == "body" or BODY_RE.match(t):
            state = "body"
            body.append(ln)
            continue
        if not t:
            continue
        if UGC_RE.match(t + "\n"):
            cur = None
            for tok in t.rstrip("-").split("-"):
                m = re.fullmatch(r"([A-Z]{2}[ZC])?(\d{3})", tok)
                if not m:
                    continue
                if m.group(1):
                    cur = m.group(1)
                if cur:
                    codes.append(cur + m.group(2))
            state = "names"
            continue
        if t.startswith("INCLUDING"):
            state = "incl"
            incl.append(t)
            continue
        if TIME_RE.match(t + "\n"):
            state = "time"
            tstamp.append(t)
            continue
        if MND_RE.match(t) or re.fullmatch(r"[A-Z0-9]{4,9}", t):
            continue                       # product title / office / PIL
        if state == "names":
            name_lines.append(t)
        elif state == "incl":
            incl.append(t)                 # city lists wrap
        elif re.fullmatch(r"[A-Z][A-Z ]{2,20}", t):
            flag.append(t)
    joined = "".join(name_lines)
    names = [n.strip() for n in joined.split("-") if n.strip()]
    return {"codes": codes, "names": names, "incl": incl, "time": tstamp,
            "flag": flag, "body": body}


def area_for(parsed, zone):
    """The ONE zone name matching `zone`, by position in the UGC list."""
    if zone and zone in parsed["codes"]:
        i = parsed["codes"].index(zone)
        if i < len(parsed["names"]):
            return parsed["names"][i]
    return parsed["names"][0] if parsed["names"] else None


def segment_to_speechify(seg, zone=None, pil=None, office=None, carrier=None):
    """One segment -> the text CRS handed Speechify.

    ⚠ THE ZONE NAME IS SPOKEN ONCE, IN THE PREAMBLE. Keeping the zone-name
    block in the body as well produced
    `"The forecast for SANTA YNEZ VALLEY- follows. SANTA YNEZ VALLEY."` --
    the name read twice. The body starts at the first `.PERIOD...` line.
    """
    p = parse_segment(seg)
    area = area_for(p, zone)
    return to_speechify(p["body"], pil=pil, area=area, office=office,
                        carrier=carrier)


def to_speechify(lines, pil=None, area=None, office=None, preamble=True,
                 carrier=None):
    """Raw AFOS lines -> the text CRS would have handed Speechify.

    ⚠ `classify()` only removes lines that were never spoken. THIS is the
    stage that converts what remains into Speechify-facing markup, and
    skipping it feeds the engine `.TONIGHT...LOW CLOUDS AND FOG` verbatim.

    Rules, all user-confirmed 2026-08-07:
      * `...` is the SAME phrase break as a period      -> ". "
      * the leading `.` of `.TONIGHT...` is NOT spoken  -> dropped
      * ALL CAPS is inert                               -> left alone
      * `PERCENT` is natural                            -> left alone
      * a zone-name line's trailing `-` is a line marker, not speech

    ⚠ NEWLINES -> SPACES. Product text is hard-wrapped; leaving the breaks in
    makes synthesis slower and less reliable.

    ⏳ NOT applied, because they are not settled:
      * `MPH`: `vip_dicta` gives "miles an hour" for LOX, but mph is
        per-office ([[reference_crs_rules_derived_empirically]]). Passed
        through unless `office == 'lox'`.
      * decade plurals (`MID 50S`): the target reading is "mid fifties";
        whether the engine already does that from the digits is untested.
      * HWO preamble (per-office, see PREAMBLE).
    """
    t = "\n".join(lines) if isinstance(lines, (list, tuple)) else lines
    t = re.sub(r"^\s*\.(?=[A-Z])", "", t, flags=re.M)   # leading '.' unspoken
    t = t.replace("...", ". ")                          # same phrase break
    t = re.sub(r"-\s*$", ".", t, flags=re.M)            # zone-name line end
    t = t.replace("\r", " ").replace("\n", " ")
    if office == "lox":
        t = re.sub(r"\bMPH\b", "miles an hour", t, flags=re.I)
    t = re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"\.\s*\.", ".", t)                      # '.. ' from '...' + '.'
    if preamble and pil:
        # `carrier`: "asr" prefers the per-office template, "global" forces the
        # old table, None keeps the old behaviour. pil_refix_harvest.py renders
        # BOTH and keeps whichever fits the recording's duration better.
        tpl = None
        if carrier == "asr":
            tpl = carrier_for(office, pil)
        if tpl is None and carrier != "asr_only":
            tpl = PREAMBLE.get(pil[:3].upper())
        if tpl:
            # strip the UGC delimiter too: a bare rstrip(". ") left
            # "SANTA YNEZ VALLEY-" in the carrier phrase
            pre = tpl.format(area=(area or "").strip(" .-") or "this area")
            t = pre + " " + t
    return t


def strip_envelope(raw):
    """-> [segment_body]. Removes only what is provably machine markup."""
    body = WMO_RE.sub("", raw)
    segs = [s for s in body.split("$$") if s.strip()]
    out = []
    for s in segs:
        s = UGC_RE.sub("", s)
        s = TIME_RE.sub("", s)
        keep = classify(s)
        txt = "\n".join(keep).strip()
        if txt:
            out.append(txt)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dump", default=None)
    a = ap.parse_args()

    rows = load_114()
    if a.dump:
        for r in rows:
            if r["stem"] == a.dump:
                for i, s in enumerate(strip_envelope(r["raw"])):
                    print(f"--- segment {i} ({len(s)} chars) ---")
                    print(s[:1200])
                return 0
        print(f"no such stem: {a.dump}")
        return 1

    OUT.mkdir(parents=True, exist_ok=True)
    flags = collections.Counter()
    sev_worst = collections.Counter()
    nseg = collections.Counter()
    per_class = collections.defaultdict(collections.Counter)
    for r in rows:
        segs = strip_envelope(r["raw"])
        nseg[r["pil"][:3]] += len(segs)
        joined = "\n".join(segs)
        (OUT / f"{r['stem']}_{r['office']}.txt").write_text(
            joined, encoding="utf-8")
        rep = crs_format.audit(joined)
        worst = rep[0][1] if rep else "clean"
        sev_worst[worst] += 1
        for name, sev, cnt, _note, _ex in rep:
            flags[(sev, name)] += cnt
            per_class[r["pil"][:3]][name] += 1

    print(f"{len(rows)} products stripped -> {OUT}\n")
    print("worst severity per product (crs_format's WARNING-derived rules):")
    for k, v in sev_worst.most_common():
        print(f"  {k:<10s} {v}")
    print("\nflags (rule fired x total occurrences):")
    for (sev, name), cnt in sorted(flags.items(),
                                   key=lambda kv: -kv[1]):
        print(f"  [{sev:<6s}] {name:<24s} {cnt}")
    print("\nby product class (products affected):")
    for k in sorted(per_class, key=lambda k: -sum(per_class[k].values())):
        top = ", ".join(f"{n}x{c}" for n, c in
                        per_class[k].most_common(4))
        print(f"  {k:<5s} {top}")

    # Constructs the warning rules do NOT cover -- the real work.
    print("\nUNCOVERED constructs present (products affected / "
          f"{len(rows)}):")
    pats = {
        "ellipsis break '...'": r"\.\.\.",
        "period label '.TONIGHT...'": r"^\.[A-Z][A-Z ]+\.\.\.",
        "MPH (per-office expansion)": r"\bMPH\b",
        "PERCENT": r"\bPERCENT\b",
        "decade plural '50S'": r"\b\d0S\b",
        "ALL-CAPS body": r"[A-Z]{6,}",
        "'INCLUDING THE CITIES OF'": r"INCLUDING THE CITIES OF",
    }
    txts = ["\n".join(strip_envelope(r["raw"])) for r in rows]
    for nm, p in pats.items():
        n = sum(1 for t in txts if re.search(p, t, re.M))
        print(f"  {nm:<32s} {n:>4d}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
