"""Recover verbatim NWS product text for the Wayback audio haul.

This is the EASY half of what `spfy4m/crs_recover.py` had to do. That tool
SEARCHED for a product using a Whisper transcript, because the off-air corpus
carries no identifier. Here the filename is (sometimes) the identifier, so
this is a lookup -- and the resulting (audio, text) pairs contain no ASR at
any point ([[feedback_verify_transcript_before_measuring]]).

KEYING -- and the two traps in it
---------------------------------
`TOPHWOICT.mp3` decomposes as CCC=TOP + NNN=HWO + XXX=ICT, and IEM's `pil`
parameter wants the 6-char NNNXXX tail.

⚠ TRAP 1: the leading CCC is the AFOS NODE, not the issuing office. HWOICT is
issued by K**ICT** while the filename says TOP. Sending `cccc=KTOP` returns
zero rows and looks exactly like "no such product".

⚠ TRAP 2: **many CRS filenames are not AFOS products at all.** The XXX field
is often an NWR TRANSMITTER/CHANNEL id rather than a station:

    ZFPLOX  real product, WFO Los Angeles zone forecast
    ZFPZ06  CRS channel 6 -- a per-transmitter cut, never disseminated
    HWRNW6  Hourly Weather Roundup, composed BY CRS from observations
    SAFNW2  likewise composed

`HWR`/`SAF` return zero at every office and date tried, while `ZFP`/`HWO`/
`CLI` return rows on the same dates. Those files are audio-only, permanently,
and that is a fact about NWR, not a failure of this tool.

REQUEST STRATEGY -- ask per OFFICE-DAY, not per file
----------------------------------------------------
One `cccc=<office>&date=<day>` call returns everything that office issued that
day (~96 rows), so 176 calls cover what 1784 per-file calls would. It is also
DEFINITIVE about trap 2: if a pil is absent from its own office's full day
listing, it was not disseminated. A per-category survey could not distinguish
that from "this station code is a CRS composite" and mislabelled `CLI`.

Pils still unmatched after that get ONE probe each (not one per capture) to
settle whether they exist anywhere, before being written off.

WHICH ISSUANCE
--------------
Routine products are issued several times a day plus `-AAA`/`-AMD` amendments.
The file on the server at crawl time is the latest issuance at or before the
capture, so we take max(entered <= capture) and search the previous day too.
The lag is RECORDED: a stale web posting shows up as a large lag, which no
amount of correct keying would otherwise reveal.

BE POLITE TO IEM -- free service, Iowa State. Reuses the persistent on-disk
cache from crs_recover, so a URL is fetched once ever and re-runs are free.

    python wb_text.py --plan              # request cost, zero requests
    python wb_text.py --limit 20          # smoke test
    python wb_text.py --all
    python wb_text.py --control           # length correlation, zero requests
"""
import argparse
import json
import re
import sqlite3
import statistics as st
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from spfy4m.crs_recover import BASE, cached_get, db as iem_db     # noqa: E402
from spfy4m.parallel import tqdm                                  # noqa: E402
from wb_harvest import DB_PATH, DATA, ERA_HI                      # noqa: E402

OUT = DATA / "wayback_text"

# ⚠ THERE ARE TWO COPIES OF THIS CORPUS AND THEY HOLD THE SAME CAPTURES.
# `DB_PATH` is the repo one; the by-speaker tree carries its own copy, and the
# Donna work reads THAT one. Verified 2026-08-12: identical `captures` (5003),
# `files` (1799) and `queries` (1220), and all 4854 digests shared -- so they
# are one corpus at two freshnesses, not two corpora.
#
# Writing only DB_PATH is how a fetch "lands" and still leaves every downstream
# Donna query looking at stale rows (134 resolved vs 954). mark_pairings.py
# already writes both; this tool now does too, rather than leaving a manual
# sync step nobody remembers. Missing mirrors are skipped, never created.
MIRROR_DBS = [Path(r"/mnt/d/__crs/wayback_by_speaker/wayback.sqlite")]


def mirror_texts(c):
    """Sync the WHOLE texts table into every sibling corpus DB that exists.

    Reads from the primary rather than from the rows this run touched, on
    purpose: `capture_rows(only_new=True)` skips everything already resolved,
    so mirroring just the run's output would leave the mirror holding whatever
    subset happened to be new that day. Copying the full table is idempotent,
    costs nothing, and converges no matter how many partial runs preceded it.

    Only the columns this tool owns are written, for the same reason the main
    insert names its columns: a mirror may carry `pairing`/`n_candidates` from
    mark_pairings.py and must not have them clobbered positionally.
    """
    cols = ("digest", "original", "timestamp", "office", "stem", "klass",
            "pil", "zone", "product_id", "entered", "lag_hours", "chars",
            "path", "status")
    rows = c.execute(f"SELECT {','.join(cols)} FROM texts").fetchall()
    sql = (f"INSERT OR REPLACE INTO texts ({','.join(cols)}) "
           f"VALUES ({','.join('?' * len(cols))})")
    for db in MIRROR_DBS:
        if not db.is_file():
            print(f"  mirror skipped, not present: {db}")
            continue
        try:
            m = sqlite3.connect(db, timeout=60)
            m.execute("PRAGMA journal_mode=WAL")
            m.executemany(sql, rows)
            m.commit()
            n = m.execute(
                "SELECT COUNT(*) FROM texts WHERE status='ok'").fetchone()[0]
            m.close()
            print(f"  mirrored {len(rows)} rows -> {db}  (status=ok now {n})")
        except sqlite3.Error as e:
            # A mirror failure must not destroy a run that already spent every
            # request; report it loudly and keep the primary write.
            print(f"  ⚠ MIRROR FAILED {db}: {e}")

ZONE_RE = re.compile(r"^([A-Z]{3})([A-Z]{2}Z\d{3})$")
# XXX is 2 OR 3 chars: the old {3} rejected 8-char stems like BUFGLFSL
# (GLF = Great Lakes forecast, SL = a lake basin) as "unkeyable".
PIL_RE = re.compile(r"^([A-Z]{3})([A-Z]{3})([A-Z0-9]{2,3})$")
MARINE = ("PZ", "AM", "GM", "LM", "LH", "LS", "LE", "LO")


def key_for(stem, office):
    """(pil, zone, klass) for a filename stem, or (None, None, why).

    ⚠ The pil is NNN + ISSUING OFFICE. It is NOT NNN + XXX.

    A stem decomposes as CCC + NNN + XXX, and XXX is a NWR transmitter or a
    zone selector -- HEA, ORF, JDF, NW5 -- never the station in the pil. This
    used to return NNN+XXX, so WBCHWRHEA was probed as `HWRHEA` and
    SEAZFPJDF as `ZFPJDF`. Those pils do not exist, IEM returns nothing, and
    the caller recorded `not_an_afos_product` -- indistinguishable from a
    product that genuinely was never disseminated. On the Donna subset that
    wrongly wrote off 53 captures spanning entire categories (all 20 NSH, all
    14 CLI, all 5 CWF, all 4 ZFP, all 4 RTP, both RWS).

    Nor is CCC the issuer: it is the AFOS node and routinely differs (trap 1
    in the module docstring).

    A handful of categories are keyed by BASIN rather than office -- GLF is
    issued as GLFLE / GLFLO, not GLFCLE. Those are not special-cased here;
    the caller resolves them from the office's own day listing, which is
    evidence rather than a guess.
    """
    m = ZONE_RE.match(stem)
    if m:
        zone = m.group(2)
        if not office:
            return None, None, "zone but no office"
        nnn = "CWF" if zone[:2] in MARINE else "ZFP"
        return f"{nnn}{office.upper()}", zone, "zone"
    m = PIL_RE.match(stem)
    if m:
        if not office:
            return None, None, "pil but no office"
        return f"{m.group(2)}{office.upper()}", None, "pil"
    return None, None, f"unkeyable stem {stem!r}"


def stem_of(original):
    """Filename stem, uppercased, query-string aware (getappsfile.php?in=...)."""
    tail = original.split(",")[-1] if "," in original else original
    tail = tail.split("?")[-1] if "?" in tail else tail
    return Path(tail).name.rsplit(".", 1)[0].upper()


def wayback_dt(ts):
    """Wayback 14-digit timestamp (UTC) -> datetime."""
    return datetime(int(ts[0:4]), int(ts[4:6]), int(ts[6:8]),
                    int(ts[8:10]), int(ts[10:12]), int(ts[12:14]),
                    tzinfo=timezone.utc)


def out_db():
    c = sqlite3.connect(DB_PATH, timeout=60)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("""CREATE TABLE IF NOT EXISTS texts (
        digest TEXT PRIMARY KEY, original TEXT, timestamp TEXT, office TEXT,
        stem TEXT, klass TEXT, pil TEXT, zone TEXT,
        product_id TEXT, entered TEXT, lag_hours REAL,
        chars INTEGER, path TEXT, status TEXT)""")
    return c


# ------------------------------------------------------------- lookups ----
def _rows(iem, url, delay):
    body, _c = cached_get(iem, url, delay)
    if not body:
        return []
    try:
        return json.loads(body).get("data") or []
    except json.JSONDecodeError:
        return []


def day_rows(iem, cccc, ymd, delay):
    """Everything one office issued on one day. The workhorse call."""
    return _rows(iem, f"{BASE}/nws/afos/list.json?cccc={cccc}&date={ymd}",
                 delay)


def pil_rows(iem, pil, ymd, delay):
    """Cross-office fallback: this pil on this day, whoever issued it."""
    return _rows(iem, f"{BASE}/nws/afos/list.json?pil={pil}&date={ymd}", delay)


def pick(rows, pil, cap_dt):
    """Latest issuance of `pil` at or before the capture instant."""
    best = None
    for r in rows:
        if r.get("pil") != pil:
            continue
        try:
            ent = datetime.fromisoformat(r["entered"].replace("Z", "+00:00"))
        except (KeyError, ValueError, AttributeError):
            continue
        if ent > cap_dt:
            continue
        if best is None or ent > best[0]:
            best = (ent, r)
    return best


def capture_rows(c, era_hi=ERA_HI, only_new=True):
    q = ("SELECT digest, timestamp, original, office FROM captures "
         "WHERE statuscode='200' AND era <= ? ")
    if only_new:
        q += "AND digest NOT IN (SELECT digest FROM texts WHERE status='ok') "
    q += "ORDER BY office, original"
    return c.execute(q, (era_hi,)).fetchall()


def run(c, iem, caps, delay):
    """Two-phase resolution. Phase 1 office-day, phase 2 one probe per pil."""
    keyed, unkeyable = [], []
    for digest, ts, orig, office in caps:
        stem = stem_of(orig)
        pil, zone, klass = key_for(stem, office)
        rec = {"digest": digest, "original": orig, "timestamp": ts,
               "office": office, "stem": stem, "klass": klass,
               "pil": pil, "zone": zone}
        (keyed if pil else unkeyable).append(rec)
    for r in unkeyable:
        r["status"] = "unkeyable"
    print(f"{len(keyed)} keyable, {len(unkeyable)} unkeyable")

    # ---- phase 1: one listing per (office, day), shared by every capture ----
    pairs = sorted({(r["office"], r["timestamp"][:8]) for r in keyed})
    print(f"phase 1: {len(pairs)} office-day listings")
    index = {}
    for office, ymd8 in tqdm(pairs, desc="office-day index", unit="day",
                             dynamic_ncols=True):
        d = f"{ymd8[:4]}-{ymd8[4:6]}-{ymd8[6:8]}"
        cccc = "K" + (office or "").upper()
        rows = day_rows(iem, cccc, d, delay)
        prev = (datetime.strptime(d, "%Y-%m-%d")
                - timedelta(days=1)).strftime("%Y-%m-%d")
        rows += day_rows(iem, cccc, prev, delay)
        index[(office, ymd8)] = rows

    for r in keyed:
        rows = index.get((r["office"], r["timestamp"][:8]), [])
        hit = pick(rows, r["pil"], wayback_dt(r["timestamp"]))
        # NNN+office is right for most categories but not all, so fall back
        # through the alternatives -- each one CHECKED AGAINST THE DAY
        # LISTING, never guessed. The listing is what that office actually
        # disseminated, so it decides.
        #
        #   NNN+XXX   some categories key by STATION, and there XXX is it.
        #             Climate is the clear case: WFO Flagstaff issues CLIFLG,
        #             not CLIFGZ, because CLI is per-station and one office
        #             issues several. Verified: keying those by office was
        #             the only regression when the office rule went in.
        #   single    categories keyed by BASIN (GLF ships as GLFLE / GLFLO,
        #             never GLFCLE). If the office issued exactly one product
        #             in this category that day, that is what the transmitter
        #             was reading. Ambiguous cases fall through untouched.
        if not hit:
            nnn = r["pil"][:3]
            in_day = {row.get("pil") for row in rows} - {None}
            alt_station = r["stem"][3:] if len(r["stem"]) > 3 else ""
            cands = []
            if alt_station and alt_station in in_day:
                cands.append(alt_station)
            same_cat = {p for p in in_day if p.startswith(nnn)} - {r["pil"]}
            if len(same_cat) == 1:
                cands.append(next(iter(same_cat)))
            for alt in cands:
                hit = pick(rows, alt, wayback_dt(r["timestamp"]))
                if hit:
                    r["pil"] = alt
                    break
        r["_hit"] = hit
        r["status"] = "matched" if hit else "not_in_office_day"

    # ---- phase 2: settle unmatched pils ONCE each, not once per capture ----
    miss = [r for r in keyed if not r["_hit"]]
    by_pil = defaultdict(list)
    for r in miss:
        by_pil[r["pil"]].append(r)
    print(f"phase 2: {len(by_pil)} distinct unmatched pils to settle "
          f"({len(miss)} captures)")
    for pil, recs in tqdm(sorted(by_pil.items()), desc="pil probes",
                          unit="pil", dynamic_ncols=True):
        probe = recs[0]
        d = wayback_dt(probe["timestamp"])
        rows = pil_rows(iem, pil, d.strftime("%Y-%m-%d"), delay)
        if not rows:
            for r in recs:
                r["status"] = "not_an_afos_product"
            continue
        # The pil IS real, just issued by another office -- resolve each one.
        for r in recs:
            dd = wayback_dt(r["timestamp"])
            rr = pil_rows(iem, pil, dd.strftime("%Y-%m-%d"), delay)
            rr += pil_rows(iem, pil,
                           (dd - timedelta(days=1)).strftime("%Y-%m-%d"), delay)
            hit = pick(rr, pil, dd)
            r["_hit"] = hit
            r["status"] = "matched" if hit else "none_before_capture"

    # ---- phase 3: pull the text for everything that resolved ----------------
    hits = [r for r in keyed if r.get("_hit")]
    print(f"phase 3: {len(hits)} products to fetch")
    for r in tqdm(hits, desc="product text", unit="prod", dynamic_ncols=True):
        ent, row = r["_hit"]
        body, _c = cached_get(iem, f"{BASE}/nwstext/{row['product_id']}", delay)
        if not body:
            r["status"] = "text_fetch_failed"
            r["product_id"] = row["product_id"]
            continue
        dest = OUT / (r["office"] or "_") / f"{r['timestamp']}_{r['stem']}.txt"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(body, encoding="utf-8")
        r.update(status="ok", product_id=row["product_id"],
                 entered=row["entered"], chars=len(body), path=str(dest),
                 lag_hours=round(
                     (wayback_dt(r["timestamp"]) - ent).total_seconds() / 3600.0,
                     2))

    out = keyed + unkeyable
    # ⚠ NAME the columns. A positional VALUES(...) list silently binds this
    # tool to the exact CREATE TABLE above, and mark_pairings.py legitimately
    # ALTERs `texts` to add `pairing`/`n_candidates` -- after which a 14-value
    # insert dies with "table texts has 16 columns but 14 values were
    # supplied", AFTER phase 3 has already spent every request. The text was
    # on disk and the cache was warm, so nothing was lost but the run.
    #
    # Columns this tool does not own are deliberately left out of the insert:
    # OR REPLACE resets them to NULL, which is what SHOULD happen, because a
    # re-fetched row may point at a different issuance and its old pairing
    # verdict no longer applies. Re-run mark_pairings.py afterwards.
    cols = ("digest", "original", "timestamp", "office", "stem", "klass",
            "pil", "zone", "product_id", "entered", "lag_hours", "chars",
            "path", "status")
    sql = (f"INSERT OR REPLACE INTO texts ({','.join(cols)}) "
           f"VALUES ({','.join('?' * len(cols))})")
    for r in out:
        c.execute(sql, tuple(r.get(k) for k in cols))
    c.commit()
    mirror_texts(c)
    return out


# -------------------------------------------------------------- control ---
def control(c):
    """POPULATION CONTROL, no requests: does text length predict audio length?

    If the keying is right, a longer product must produce a longer recording --
    they are the same speech. A collapsed correlation means we are pairing
    audio with the wrong text. Unlike a spot check this needs no ground truth
    and no engine; it cannot prove one pair right, only that the SET is sane.

    ⚠ Zone-class rows are EXPECTED to correlate worse: the recovered text is
    the whole multi-zone product while the audio is one zone of it, so they
    are reported separately rather than averaged into a flattering number.

    ⚠⚠ THE OLD ">0.8 / <0.5" THRESHOLD WAS NEVER ACHIEVABLE AND HAS BEEN
    REMOVED. It was written down without measuring what a KNOWN-GOOD set
    scores, and the answer, measured 2026-08-12 on the 96 verified pairs in
    `wb_pairs.json` with a paired design (same recordings, same durations,
    only the text length swapped):

        segmented text  vs duration    0.899     <- the real ceiling
        WHOLE product   vs duration    0.108     <- what THIS control computes

    So on pairs that CANNOT be mis-keyed, this statistic scores 0.108. A
    corpus reading of 0.334 is therefore ABOVE what known-good material scores
    here, and is not evidence of anything about the keying. The cause is that
    CRS speaks a fraction of a long product -- median 13.9x more characters in
    the product than in the piece actually broadcast, nseg up to 21 -- so
    whole-product length simply does not predict one recording's duration.

    This function is consequently a WEAK-SIGNAL SANITY CHECK, not a keying
    verdict. It can still catch a gross catastrophe (a near-zero or negative
    correlation over a large n), and that is all it is entitled to say.
    Adjudicating the keying needs a segmenter; until one exists, use
    `pairing='forced'` and content verification instead.
    """
    rows = c.execute(
        "SELECT t.chars, c.length, t.lag_hours, t.klass FROM texts t "
        "JOIN captures c ON c.digest=t.digest "
        "WHERE t.status='ok' AND t.chars>0 AND c.length>0").fetchall()
    if len(rows) < 8:
        print(f"\nonly {len(rows)} pairs -- too few to correlate")
        return

    def corr(sub):
        xs = [r[0] for r in sub]
        ys = [r[1] for r in sub]
        if len(sub) < 8:
            return None
        mx, my = st.mean(xs), st.mean(ys)
        num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
        den = (sum((x - mx) ** 2 for x in xs)
               * sum((y - my) ** 2 for y in ys)) ** .5
        return num / den if den else 0.0

    print(f"\nLENGTH CONTROL over {len(rows)} pairs")
    allr = corr(rows)
    print(f"  ALL          corr(product chars, audio bytes) = "
          f"{allr if allr is None else round(allr, 3)}")
    for k in sorted({r[3] for r in rows}):
        sub = [r for r in rows if r[3] == k]
        rk = corr(sub)
        note = "  (whole product vs one zone -- expected weaker)" \
            if k == "zone" else ""
        print(f"  klass {k:5s} n={len(sub):4d}  "
              f"corr = {rk if rk is None else round(rk, 3)}{note}")
    print("  CALIBRATION: known-good pairs score 0.108 on this exact")
    print("  statistic (0.899 once the text is segmented to what was")
    print("  actually broadcast). Read it as a catastrophe detector only --")
    print("  it CANNOT adjudicate the keying. See the docstring.")

    lags = sorted(x for x in (q[2] for q in rows) if x is not None)
    if lags:
        print(f"  lag hours: median {st.median(lags):.1f}  "
              f"p90 {lags[int(.9 * len(lags)) - 1]:.1f}  max {max(lags):.1f}")
        print("  large lag = the web copy was STALE; the text may predate "
              "what the audio actually says")


def plan(c):
    caps = capture_rows(c, only_new=False)
    keyed = [r for r in caps if key_for(stem_of(r[2]), r[3])[0]]
    pairs = {(r[3], r[1][:8]) for r in keyed}
    pils = Counter(key_for(stem_of(r[2]), r[3])[0] for r in keyed)
    print(f"captures era<={ERA_HI}: {len(caps)}   keyable: {len(keyed)}")
    print(f"office-day listings : {len(pairs)} x2 (day + previous)")
    print(f"distinct pils       : {len(pils)}")
    print("\ntop pils")
    for p, n in pils.most_common(15):
        print(f"  {p}  {n}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=20)
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--delay", type=float, default=1.5)
    ap.add_argument("--control", action="store_true")
    ap.add_argument("--plan", action="store_true")
    ap.add_argument("--mirror", action="store_true",
                    help="sync texts into MIRROR_DBS and exit; zero requests")
    a = ap.parse_args()

    c = out_db()
    if a.control:
        control(c)
        return 0
    if a.plan:
        plan(c)
        return 0
    if a.mirror:
        mirror_texts(c)
        return 0

    caps = capture_rows(c)
    if not a.all:
        caps = caps[:a.limit]
    print(f"{len(caps)} capture(s), delay {a.delay}s\n")

    res = run(c, iem_db(), caps, a.delay)
    print("\nSTATUS")
    for k, v in Counter(r["status"] for r in res).most_common():
        print(f"  {k:24s} {v}")
    ok = [r for r in res if r["status"] == "ok"]
    if ok:
        print(f"\n{len(ok)} products written under {OUT}")
        for r in ok[:10]:
            print(f"  {r['stem']:12s} {r['pil']:8s} lag {r['lag_hours']:7.1f}h "
                  f"{r['chars']:7d} ch  {r['product_id']}")
    control(c)
    return 0


if __name__ == "__main__":
    sys.exit(main())
