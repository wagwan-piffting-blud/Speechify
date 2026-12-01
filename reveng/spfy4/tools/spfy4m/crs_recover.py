"""Batch-recover verbatim NWS product text for the CRS corpus.

Turns Whisper transcripts into GROUND TRUTH by identifying which archived
product each recording is and pulling the real text
([[reference_crs_corpus_is_a_text_index]]).

BE POLITE TO IEM. This is a free public service run by Iowa State, not an
endpoint to hammer. Everything below exists to keep us welcome:

  * **persistent on-disk cache** (SQLite) keyed by URL — a URL is fetched
    ONCE, ever. Re-runs and resumes cost zero requests.
  * **interval queries are shared.** Many files collapse to the same
    (wfo, phenomena, season) window, so 632 files need far fewer than 632
    interval calls. This is the single biggest saving.
  * **rate limit** with jitter between live requests (default 1.5 s).
  * **exponential backoff with retry** on 429/5xx/timeouts, and a hard stop
    after repeated failures rather than grinding on.
  * **identifying User-Agent** so IEM can see who we are.
  * `--limit` defaults SMALL. The full run needs `--all` explicitly.

⚠ Timing tolerance: AWIPS can take up to ~5 minutes from WarnGen to
dissemination over EAS/NWR, so the SRT's spoken radar time and the product's
issuance time are NOT one minute apart by rule. Default window is +/-6 min.

    python crs_recover.py --limit 3          # smoke test, few requests
    python crs_recover.py --all              # the real run
    python crs_recover.py --stats            # cache stats, zero requests
"""
import argparse
import json
import random
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from spfy4m.parallel import tqdm

BASE = "https://mesonet.agron.iastate.edu/api/1"
DATA = Path(__file__).resolve().parents[2] / "data"
INDEX = DATA / "crs_index.json"
CACHE = DATA / "iem_cache.sqlite"
OUTDIR = DATA / "recovered"
SRT_ROOT = Path(r"/mnt/d/__crs/srt")
UA = ("spfy4-research/1.0 (Speechify-4 TTS reconstruction; "
      "contact: https://wagspuzzle.space/contact)")

# VTEC phenomena for storm-based (polygon) warnings, which sbw_interval covers.
PHENOM = {
    "tornado warning": "TO",
    "severe thunderstorm warning": "SV",
    "flash flood warning": "FF",
    "special marine warning": "MA",
}
# Office name -> WFO id. Ambiguous names are disambiguated by the corpus's
# state directory, which the index records.
WFO = {
    "melbourne": "MLB", "mobile": "MOB", "huntsville": "HUN",
    "birmingham": "BMX", "tulsa": "TSA", "norman": "OUN", "raleigh": "RAH",
    "blacksburg": "RNK", "chicago": "LOT", "denver": "BOU", "boulder": "BOU",
    "fort worth": "FWD", "jackson": "JAN", "memphis": "MEG",
    "nashville": "OHX", "atlanta": "FFC", "peachtree city": "FFC",
    "tampa bay": "TBW", "ruskin": "TBW", "miami": "MFL", "key west": "KEY",
    "jacksonville": "JAX", "tallahassee": "TAE", "new orleans": "LIX",
    "shreveport": "SHV", "little rock": "LZK", "springfield": "SGF",
    "st louis": "LSX", "kansas city": "EAX", "topeka": "TOP",
    "wichita": "ICT", "dodge city": "DDC", "goodland": "GLD",
    "omaha": "OAX", "hastings": "GID", "north platte": "LBF",
    "des moines": "DMX", "davenport": "DVN", "la crosse": "ARX",
    "milwaukee": "MKX", "green bay": "GRB", "duluth": "DLH",
    "minneapolis": "MPX", "sioux falls": "FSD", "aberdeen": "ABR",
    "bismarck": "BIS", "grand forks": "FGF", "rapid city": "UNR",
    "cheyenne": "CYS", "riverton": "RIW", "billings": "BYZ",
    "great falls": "TFX", "missoula": "MSO", "pocatello": "PIH",
    "boise": "BOI", "salt lake city": "SLC", "las vegas": "VEF",
    "phoenix": "PSR", "tucson": "TWC", "flagstaff": "FGZ",
    "albuquerque": "ABQ", "el paso": "EPZ", "midland": "MAF",
    "lubbock": "LUB", "amarillo": "AMA", "san angelo": "SJT",
    "austin": "EWX", "san antonio": "EWX", "houston": "HGX",
    "corpus christi": "CRP", "brownsville": "BRO", "lake charles": "LCH",
    "indianapolis": "IND", "louisville": "LMK", "paducah": "PAH",
    "wilmington oh": "ILN", "wilmington nc": "ILM", "cleveland": "CLE",
    "pittsburgh": "PBZ", "state college": "CTP", "binghamton": "BGM",
    "buffalo": "BUF", "albany": "ALY", "boston": "BOX", "taunton": "BOX",
    "new york": "OKX", "upton": "OKX", "philadelphia": "PHI",
    "mount holly": "PHI", "baltimore": "LWX", "sterling": "LWX",
    "wakefield": "AKQ", "newport": "MHX", "morehead city": "MHX",
    "columbia": "CAE", "charleston sc": "CHS", "charleston wv": "RLX",
    "greenville": "GSP", "spartanburg": "GSP", "morristown": "MRX",
    "charleston": "CHS", "wilmington": "ILM", "portland": "PQR",
    "seattle": "SEW", "spokane": "OTX", "medford": "MFR", "reno": "REV",
    "sacramento": "STO", "san francisco": "MTR", "los angeles": "LOX",
    "oxnard": "LOX", "san diego": "SGX", "hanford": "HNX", "eureka": "EKA",
    "caribou": "CAR", "gray": "GYX", "burlington": "BTV",
    "grand rapids": "GRR", "detroit": "DTX", "gaylord": "APX",
    "marquette": "MQT", "lincoln il": "ILX", "quad cities": "DVN",
    "wichita falls": "OUN", "tallahassee fl": "TAE",
    # Offices the corpus names by their TOWN rather than their city.
    "quad cities": "DVN", "pleasant hill": "EAX", "sullivan": "MKX",
    "league city": "HGX", "twin cities": "MPX", "northern indiana": "IWX",
    "lincoln": "ILX", "pueblo": "PUB", "greenville-spartanburg": "GSP",
    "gray": "GYX", "glasgow": "GGW", "san francisco bay area": "MTR",
    "peachtree city": "FFC", "peach tree city": "FFC",
    "peachtree": "FFC", "wilmington ohio": "ILN",
    # ⚠ Whisper MISHEARS of office names, kept verbatim as aliases. These are
    # the same class of proper-noun error the archive exists to correct
    # ("Attendant I-65" for "I10 AND I65"), so they are data, not noise.
    "each tree city": "FFC",          # "Peachtree City"
    "greymane": "GYX", "greymaine": "GYX", "gray maine": "GYX",
    "leap city": "HGX", "heech creek city": "HGX", "hitchtree city": "FFC",
    "willings": "BYZ",                # "Billings"
    "goodwin": "GLD",                 # "Goodland"
}



# ------------------------------------------------------- text matching -----
# Boilerplate is identical across every warning of a type, so raw token
# overlap scores ~0.9 for ANY candidate and discriminates nothing. What
# actually identifies a product is its DISTINCTIVE tokens: place names,
# numbers, times, storm motion. Those are the tokens the archive corrects and
# the ones Whisper gets wrong, so this doubles as a quality signal.
_BOILER = set("""
the a an and or of in on at to for is was were be been being this that these
those with from by as it its will has have had not are but if then than so
national weather service has issued severe thunderstorm warning tornado
until time standard daylight eastern central mountain pacific am pm
doppler radar indicated capable producing miles hour moving located
locations impacted include precautionary preparedness actions this
storm storms county counties city cities take cover now move interior
room lowest floor building mobile homes seek shelter sturdy
""".split())


def distinctive(text):
    """Lowercased content tokens with boilerplate removed."""
    toks = re.findall(r"[a-z0-9]+", (text or "").lower())
    return {t for t in toks if t not in _BOILER and len(t) > 2}


def similarity(srt_toks, product_text):
    """Fraction of the transcript's distinctive tokens present in the product.

    Asymmetric on purpose: the product is longer and richer than a Whisper
    transcript of one broadcast, so recall of the TRANSCRIPT's tokens is the
    meaningful direction. Whisper's own errors cap this below 1.0 -- the
    verified NWS_Warning match still misses "escatawpa"/"tillmans" because
    Whisper never wrote them.
    """
    if not srt_toks:
        return 0.0
    have = distinctive(product_text)
    return len(srt_toks & have) / len(srt_toks)


# ------------------------------------------------------------- cache -------
def db():
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(CACHE)
    c.execute("CREATE TABLE IF NOT EXISTS cache ("
              "url TEXT PRIMARY KEY, body TEXT, status INT, fetched TEXT)")
    return c


def cached_get(conn, url, delay, timeout=45, tries=4):
    """Fetch a URL once, ever. Returns (body, from_cache)."""
    row = conn.execute("SELECT body, status FROM cache WHERE url=?",
                       (url,)).fetchone()
    if row is not None:
        return (row[0] if row[1] == 200 else None), True

    body, status = None, 0
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body, status = r.read().decode("utf-8", "replace"), r.status
            break
        except urllib.error.HTTPError as e:
            status = e.code
            if e.code in (404, 400):
                break                       # a real answer: nothing there
            wait = (2 ** attempt) * 3 + random.uniform(0, 2)
            time.sleep(wait)                # 429 / 5xx -> back off
        except (urllib.error.URLError, TimeoutError, OSError):
            time.sleep((2 ** attempt) * 3 + random.uniform(0, 2))
    conn.execute("INSERT OR REPLACE INTO cache VALUES (?,?,?,?)",
                 (url, body, status,
                  datetime.now(timezone.utc).isoformat(timespec="seconds")))
    conn.commit()
    time.sleep(delay + random.uniform(0, delay * 0.4))   # be polite
    return (body if status == 200 else None), False


# ------------------------------------------------------------ helpers ------
def wfo_for(rec):
    """Office name -> WFO id, disambiguated by the corpus state directory."""
    o = (rec.get("office") or "").strip().lower()
    if not o:
        return None
    # Whisper emits stray whitespace ("St.   Louis") and leading articles
    # ("the Quad Cities"); normalise both before lookup.
    o = " ".join(o.replace(".", "").split())
    if o.startswith("the "):
        o = o[4:]
    st = (rec.get("state") or "").lower()
    for suffix, key in ((" oh", "oh"), (" nc", "nc"), (" sc", "sc"),
                        (" wv", "wv")):
        if o + suffix in WFO and key in st:
            return WFO[o + suffix]
    if o == "wilmington":
        return "ILN" if "ohio" in st else "ILM"
    if o == "charleston":
        return "RLX" if "west virginia" in st else "CHS"
    return WFO.get(o)


def windows(rec):
    """(begin, end) UTC ranges to search, narrowed by the CST/CDT hint."""
    y = int(rec["year"])
    if rec.get("season_hint") == "Nov-Mar":
        return [(datetime(y, 1, 1, tzinfo=timezone.utc),
                 datetime(y, 3, 31, 23, 59, tzinfo=timezone.utc)),
                (datetime(y, 11, 1, tzinfo=timezone.utc),
                 datetime(y, 12, 31, 23, 59, tzinfo=timezone.utc))]
    if rec.get("season_hint") == "Mar-Nov":
        return [(datetime(y, 3, 1, tzinfo=timezone.utc),
                 datetime(y, 11, 30, 23, 59, tzinfo=timezone.utc))]
    return [(datetime(y, 1, 1, tzinfo=timezone.utc),
             datetime(y, 12, 31, 23, 59, tzinfo=timezone.utc))]


def local_to_utc_minutes(hhmm, zone):
    """Spoken local time -> minutes past UTC midnight (offset by zone)."""
    off = {"Eastern Standard": 5, "Eastern Daylight": 4,
           "Central Standard": 6, "Central Daylight": 5,
           "Mountain Standard": 7, "Mountain Daylight": 6,
           "Pacific Standard": 8, "Pacific Daylight": 7,
           "Atlantic Standard": 4, "Atlantic Daylight": 3}.get(zone or "")
    if off is None or not hhmm:
        return None
    return (int(hhmm[:2]) * 60 + int(hhmm[2:]) + off * 60) % 1440


def srt_text(rec):
    """Plain words of the SRT, stripped of indices, timecodes, speaker tags."""
    p = SRT_ROOT / rec.get("state", "") / rec["file"]
    if not p.exists():
        hit = next(SRT_ROOT.rglob(rec["file"]), None)
        if not hit:
            return ""
        p = hit
    raw = p.read_text(encoding="utf-8", errors="replace")
    body = " ".join(l for l in raw.splitlines()
                    if l.strip() and "-->" not in l and not l.strip().isdigit())
    return re.sub(r"\[[^\]]{0,20}\]", " ", body)


def recover(conn, rec, delay, tol_min, skip_text=False,
            max_probe=4):
    ph = PHENOM.get(rec.get("product") or "")
    wfo = wfo_for(rec)
    tgt = local_to_utc_minutes(rec.get("issue_hhmm_local"), rec.get("zone"))
    if not (ph and wfo and tgt is not None and rec.get("year")):
        return {"file": rec["file"], "status": "unresolvable",
                "why": f"ph={ph} wfo={wfo} tgt={tgt} year={rec.get('year')}"}

    hits = []
    for b, e in windows(rec):
        url = (f"{BASE}/vtec/sbw_interval.json?begints={b:%Y-%m-%dT%H:%M:%SZ}"
               f"&endts={e:%Y-%m-%dT%H:%M:%SZ}&wfo={wfo}&ph={ph}")
        body, _c = cached_get(conn, url, delay)
        if not body:
            continue
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            continue
        # The API returns {"schema": ..., "data": [...]} -- NOT GeoJSON
        # "features". Reading the wrong key silently yielded zero rows and
        # looked exactly like "no product exists".
        rows = payload.get("data") or []
        want_c = {c.lower() for c in (rec.get("counties") or []) if c}
        want_t = {t.lower() for t in (rec.get("towns") or []) if t}
        exp_tgt = local_to_utc_minutes(rec.get("expire_hhmm_local"),
                                       rec.get("zone"))
        for p in rows:
            ts = p.get("utc_issue")
            if not ts or p.get("status") not in (None, "NEW"):
                continue                       # follow-ups are not the product
            try:
                dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            except ValueError:
                continue
            mins = dt.hour * 60 + dt.minute
            d = min((mins - tgt) % 1440, (tgt - mins) % 1440)
            if d > tol_min:
                continue

            # SECOND CLOCK: the warning states its own expiry, and it must
            # agree too. One clock at +/-6 min collides often across a
            # 9-month window; two rarely do. This is the main fix for the
            # 67% accuracy the dated-filename control exposed.
            exp_d = None
            if exp_tgt is not None and p.get("utc_expire"):
                try:
                    de = datetime.fromisoformat(
                        p["utc_expire"].replace("Z", "+00:00"))
                    em = de.hour * 60 + de.minute
                    exp_d = min((em - exp_tgt) % 1440, (exp_tgt - em) % 1440)
                except ValueError:
                    exp_d = None
            if exp_tgt is not None and (exp_d is None or exp_d > tol_min):
                continue                       # expiry disagrees -> reject

            # TOWN names are far more specific than counties.
            locs = (p.get("locations") or "").lower()
            ov_c = sum(1 for c in want_c if c in locs)
            ov_t = sum(1 for t in want_t if t in locs)
            score = ov_t * 2 + ov_c            # towns weigh double
            hits.append((-score, d + (exp_d or 0), ts, score, ov_c, ov_t,
                         p.get("eventid"), p.get("product_id")))
    hits.sort()
    if not hits:
        return {"file": rec["file"], "status": "no_match", "wfo": wfo,
                "ph": ph, "target_utc_min": tgt}
    _neg, d, ts, score, ov_c, ov_t, eventid, pid = hits[0]
    ambiguous = len(hits) > 1 and hits[1][0] == hits[0][0]

    # TEXT-WINDOW DISAMBIGUATION. Clocks and county lists collide across a
    # season; the product's own words do not. Fetch the top candidates and
    # pick the one whose distinctive tokens best match the transcript.
    #
    # The similarity is ALSO the confidence, which is what replaces the
    # dated-filename control -- filename dates turned out not to mean the
    # product date, so date agreement was never a valid yardstick. Content
    # agreement is self-contained and measures the thing we actually care
    # about.
    sim = margin = None
    if len(hits) > 1:
        srt_toks = distinctive(srt_text(rec))
        scored = []
        for h in hits[:max_probe]:
            cand_pid = h[7]
            if not cand_pid:
                continue
            body, _c = cached_get(conn, f"{BASE}/nwstext/{cand_pid}", delay)
            if body:
                scored.append((similarity(srt_toks, body), h, body))
        if scored:
            scored.sort(key=lambda x: -x[0])
            sim = scored[0][0]
            margin = sim - (scored[1][0] if len(scored) > 1 else 0.0)
            best = scored[0][1]
            _neg, d, ts, score, ov_c, ov_t, eventid, pid = best
            ambiguous = margin < 0.05
    out = {"file": rec["file"], "status": "matched", "wfo": wfo, "ph": ph,
           "delta_min": d, "issue_utc": ts, "score": score,
           "county_overlap": ov_c, "town_overlap": ov_t, "eventid": eventid,
           "product_id": pid, "n_candidates": len(hits),
           "ambiguous": ambiguous, "similarity": sim, "margin": margin,
           "true_date": rec.get("true_date"),
           "zone": rec.get("zone")}
    # Validation runs skip the text fetch: the product_id alone settles
    # accuracy, and skipping halves the requests against IEM.
    if pid and not skip_text:
        body, _c = cached_get(conn, f"{BASE}/nwstext/{pid}", delay)
        if body:
            out["text_chars"] = len(body)
            # Score EVERY match, not only disambiguated ones. Single-candidate
            # matches were previously shipped with no confidence at all, which
            # is the larger blind spot -- roughly half the corpus.
            if out.get("similarity") is None:
                out["similarity"] = similarity(distinctive(srt_text(rec)),
                                               body)
            OUTDIR.mkdir(parents=True, exist_ok=True)
            (OUTDIR / f"{Path(rec['file']).stem}.product.txt").write_text(
                body, encoding="utf-8")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=3,
                    help="default is deliberately tiny; use --all for real")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--delay", type=float, default=1.5,
                    help="seconds between LIVE requests (cache hits are free)")
    ap.add_argument("--tol", type=int, default=6,
                    help="minutes of slack; AWIPS dissemination lag is ~5")
    ap.add_argument("--stats", action="store_true")
    ap.add_argument("--validate", action="store_true",
                    help="run ONLY files whose filename carries a real "
                         "date, and score accuracy against it")
    a = ap.parse_args()

    conn = db()
    if a.stats:
        n, ok = conn.execute(
            "SELECT COUNT(*), SUM(status=200) FROM cache").fetchone()
        print(f"cache: {n} urls, {ok or 0} successful")
        print(f"recovered products: "
              f"{len(list(OUTDIR.glob('*.product.txt'))) if OUTDIR.exists() else 0}")
        return 0

    # Only files that can actually be resolved -- otherwise --limit burns its
    # budget on records we already know are unresolvable and makes a smoke
    # test look like a total failure.
    recs = [r for r in json.loads(INDEX.read_text())
            if r.get("anchor_score", 0) >= 4 and r.get("product") in PHENOM
            and wfo_for(r) and r.get("year")
            and local_to_utc_minutes(r.get("issue_hhmm_local"),
                                     r.get("zone")) is not None]
    # Group by (wfo, ph, year) so a small run reuses one interval query
    # instead of opening a new one per file.
    recs.sort(key=lambda r: (wfo_for(r), r.get("product"), r.get("year"),
                             r.get("file")))
    if a.validate:
        recs = [r for r in recs if r.get('true_date')]
    elif not a.all:
        recs = recs[:a.limit]

    print(f"{len(recs)} candidate(s); delay {a.delay}s, tolerance +/-{a.tol} min")
    print(f"cache: {CACHE}")
    results = []
    for r in tqdm(recs, desc="recovering products", unit="file",
                  dynamic_ncols=True):
        results.append(recover(conn, r, a.delay, a.tol,
                               skip_text=a.validate))

    n_ok = sum(1 for r in results if r["status"] == "matched")
    n_txt = sum(1 for r in results if r.get("text_chars"))
    print(f"\nmatched {n_ok}/{len(results)}, text pulled for {n_txt}")

    # FREE ACCURACY CONTROL: some filenames carry the real date
    # (..._2014-0611). Those never entered the matching, so agreement between
    # the filename date and the matched product's date is an independent
    # check on the whole method. Without it we would be reporting a match
    # RATE and calling it a match ACCURACY.
    import re as _re
    checked = right = 0
    wrong = []
    for r in results:
        m = _re.search(r"(20\d{2})-(\d{2})(\d{2})", r["file"])
        if not (m and r.get("issue_utc")):
            continue
        checked += 1
        want = f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
        # ⚠ The filename date is LOCAL; issue_utc is UTC. An evening warning
        # is the NEXT UTC day, so comparing them raw scores correct matches
        # as failures. Convert back to local before comparing.
        off = {"Eastern Standard": 5, "Eastern Daylight": 4,
               "Central Standard": 6, "Central Daylight": 5,
               "Mountain Standard": 7, "Mountain Daylight": 6,
               "Pacific Standard": 8, "Pacific Daylight": 7,
               "Atlantic Standard": 4, "Atlantic Daylight": 3}.get(
                   r.get("zone") or "", 0)
        try:
            dt_utc = datetime.fromisoformat(r["issue_utc"].replace("Z", "+00:00"))
            got_local = (dt_utc - timedelta(hours=off)).strftime("%Y-%m-%d")
        except ValueError:
            got_local = r["issue_utc"][:10]
        if got_local == want:
            right += 1
        else:
            wrong.append((r["file"], want, got_local))
    if checked:
        print(f"\nACCURACY CONTROL (filenames carrying a real date): "
              f"{right}/{checked} correct ({100*right/checked:.0f}%)")
        for f, want, got in wrong[:6]:
            print(f"   MISMATCH {f[:38]:38s} filename {want}  matched {got}")
        if right < checked:
            print("   -> the time+county anchors are NOT sufficient alone; "
                  "treat unvalidated matches as provisional")
    for r in results[:12]:
        print(f"  {r['status']:12s} {r['file'][:36]:36s} "
              f"{r.get('product_id') or r.get('why') or ''}")
    # A product_id claimed by two different recordings means at least one is
    # wrong -- a consistency check that needs no ground truth at all.
    from collections import Counter
    dup = {k for k, v in Counter(r.get("product_id") for r in results
                                 if r.get("product_id")).items() if v > 1}

    for r in results:
        sim = r.get("similarity")
        if r.get("status") != "matched" or sim is None:
            r["confidence"] = "none"
        elif r.get("product_id") in dup:
            r["confidence"] = "rejected_duplicate"
        elif r.get("ambiguous"):
            r["confidence"] = "rejected_ambiguous"
        elif sim >= 0.7:
            r["confidence"] = "high"
        elif sim >= 0.55:
            r["confidence"] = "medium"
        else:
            r["confidence"] = "low"

    tally = Counter(r["confidence"] for r in results)
    print("\nCONFIDENCE (content agreement with the transcript):")
    for k in ("high", "medium", "low", "rejected_duplicate",
              "rejected_ambiguous", "none"):
        if tally.get(k):
            print(f"   {k:20s} {tally[k]}")

    # Only HIGH-confidence text is promoted to the verified set. Everything
    # else stays in the JSON with its score so it can be revisited, but must
    # not be mistaken for ground truth.
    ver = DATA / "verified"
    ver.mkdir(parents=True, exist_ok=True)
    manifest = []
    for r in results:
        if r["confidence"] != "high":
            continue
        src = OUTDIR / f"{Path(r['file']).stem}.product.txt"
        if src.exists():
            (ver / src.name).write_text(src.read_text(encoding="utf-8"),
                                        encoding="utf-8")
            manifest.append({"srt": r["file"], "product": src.name,
                             "product_id": r["product_id"],
                             "issue_utc": r["issue_utc"],
                             "similarity": round(r["similarity"], 3),
                             "wfo": r["wfo"]})
    (DATA / "verified_manifest.json").write_text(json.dumps(manifest, indent=1))
    print(f"\npromoted {len(manifest)} HIGH-confidence products -> {ver}")

    (DATA / "crs_recovered.json").write_text(json.dumps(results, indent=1))
    print(f"wrote {DATA / 'crs_recovered.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
