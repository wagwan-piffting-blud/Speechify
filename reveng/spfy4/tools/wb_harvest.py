"""Harvest NWS CRS audio out of the Wayback Machine.

WHY CDX AND NOT SELENIUM
------------------------
The Wayback Machine publishes its own capture index -- the CDX API -- so a
wildcard query returns every snapshot it holds as structured rows, without
rendering a page or guessing a directory listing. It also returns the SHA1
`digest` of each payload, which is what lets us collapse a decade of identical
weekly re-captures down to the genuinely distinct files BEFORE downloading
anything. A browser driver would be slower, blinder and far less polite.

WHAT WE ARE LOOKING FOR
-----------------------
NWS offices published their CRS (Console Replacement System) audio to the web:
the very same synthesiser output that went out over NOAA Weather Radio, but
taken from the file server instead of off-air. That makes it DIRECT audio --
no tape, no receiver, no mic. Every measurement ceiling in the S4 project is a
channel limit ([[project_direct_audio_corpus_incoming]]), so this is a
category upgrade, not just more data.

Better still, the filenames are AFOS PILs -- `TOPHWOICT` = Topeka-issued
Hazardous Weather Outlook for ICT -- so each audio file names the exact text
product to pull from the IEM archive
([[reference_nws_product_archive_ground_truth]]). Audio plus verbatim source
text, with no ASR anywhere in the loop.

⚠ ERA -- THE HARD CUTOFF IS 2015. **CRS was discontinued in 2015**, replaced
by BMH, which speaks "New Paul" -- **NeoSpeech VoiceText**, an entirely
separate engine and vendor from Speechify Tom (and not to be confused with
Nuance VE Tom, which is a different lineage again,
[[reference_nuance_ve_tom]]). Audio published after that is worse than useless
here: it would silently pollute every S3-vs-S4 comparison with a voice sharing
nothing but the broadcast format. Pre-2008 captures predate S4. The usable
window is therefore **2008-2015 inclusive**.

⚠ Capture year is NOT synthesis year. A file synthesised in 2013 can sit on a
web server and first be captured in 2016. So enumeration keeps EVERYTHING (an
index row is free) while `fetch` defaults to the 2008-2015 window. That way a
stale-file case stays recoverable instead of being discarded at scan time.
Nothing here decides voice identity -- that is a listening/measurement job.

    python wb_harvest.py enumerate            # CDX sweep -> sqlite (restartable)
    python wb_harvest.py report               # what we found, before fetching
    python wb_harvest.py fetch [--era 2008 2015] [--wav-only] [--limit N]
"""
import argparse
import json
import os
import re
import sqlite3
import sys
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

try:
    from tqdm import tqdm
except ImportError:                                         # noqa: BLE001
    def tqdm(it, **kw):
        return it

UA = "spfy-archive-research/1.0 (+https://wagspuzzle.space/contact)"
CDX = "http://web.archive.org/cdx/search/cdx"
WB = "https://web.archive.org/web/{ts}id_/{url}"

DATA = Path(__file__).resolve().parent.parent / "data"
DB_PATH = DATA / "wayback.sqlite"
OUT_ROOT = Path(r"/mnt/d/__crs/wayback")

AUDIO_FILTER = "original:.*\\.(wav|mp3|WAV|MP3)$"

# CRS ran until 2015; BMH ("New Paul") after. See the module docstring.
ERA_LO, ERA_HI = 2008, 2015

# Every WFO, every region. Offices moved between regional hosts over the years
# and the hosts outlived the moves, so each office is swept against every host
# rather than only its "own" region. A miss costs one fast empty query.
OFFICES = sorted(set("""
abq abr afc afg ajk akq aly ama apx arx bgm bis bmx boi bou box bro btv buf
byz cae car chs cle crp ctp cys ddc dlh dmx dtx dvn eax eka epz ewx ffc fgf
fgz fsd fwd ggw gid gjt gld grb grr gsp gum gyx hfo hgx hnx hun ict iln ilm
ilx ind iwx jan jax jkl key lbf lch lix lkn lmk lot lox lsx lub lwx lzk maf
meg mfl mfr mhx mkx mlb mob mpx mqt mrx mso mtr oax ohx okx otx oun pah pbz
pdt phi pih pqr psr pub rah rev riw rlx rnk sew sgf sgx shv sjt sju slc
sto tae tbw tfx top tsa twc unr vef
""".split()))

# (host, path template). `{o}` is the office id. Derived from probe 2, which
# found four different conventions -- there is no single pattern to guess at.
SHAPES = [
    ("www.crh.noaa.gov",  "www.crh.noaa.gov/images/{o}/*"),
    ("www.crh.noaa.gov",  "www.crh.noaa.gov/{o}/*"),
    ("www.srh.noaa.gov",  "www.srh.noaa.gov/images/{o}/*"),
    ("www.srh.noaa.gov",  "www.srh.noaa.gov/{o}/*"),
    ("www.erh.noaa.gov",  "www.erh.noaa.gov/images/{o}/*"),
    ("www.erh.noaa.gov",  "www.erh.noaa.gov/{o}/*"),
    ("www.wrh.noaa.gov",  "www.wrh.noaa.gov/images/{o}/*"),
    ("www.wrh.noaa.gov",  "www.wrh.noaa.gov/{o}/*"),
    ("www.weather.gov",   "www.weather.gov/media/{o}/*"),
    ("www.weather.gov",   "www.weather.gov/images/{o}/*"),
]

_throttle = threading.Semaphore(1)
_last = [0.0]
MIN_GAP = 0.12          # seconds between requests, globally. Be a good guest.


def _pace():
    with _throttle:
        dt = time.time() - _last[0]
        if dt < MIN_GAP:
            time.sleep(MIN_GAP - dt)
        _last[0] = time.time()


def _get(url, timeout=180, tries=5):
    """GET with backoff. Returns bytes, or None if it never succeeded."""
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    for attempt in range(tries):
        _pace()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            # 404/403 are terminal for this URL; 429/5xx deserve a retry.
            if e.code in (404, 403, 451):
                return None
            if attempt == tries - 1:
                return None
            time.sleep(min(60, 3 * (2 ** attempt)))
        except Exception:                                   # noqa: BLE001
            if attempt == tries - 1:
                return None
            time.sleep(min(30, 2 * (attempt + 1)))
    return None


def cdx_rows(pattern, **extra):
    """All CDX rows for a wildcard pattern, as dicts."""
    q = {"url": pattern, "output": "json",
         "fl": "urlkey,timestamp,original,mimetype,statuscode,digest,length",
         "collapse": "digest", "filter": AUDIO_FILTER}
    q.update(extra)
    body = _get(CDX + "?" + urllib.parse.urlencode(q))
    if not body:
        return []
    try:
        rows = json.loads(body.decode("utf-8", "replace"))
    except json.JSONDecodeError:
        return []
    if not rows:
        return []
    hdr = rows[0]
    return [dict(zip(hdr, r)) for r in rows[1:]]


# ------------------------------------------------------------------ db ----
def db():
    DATA.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB_PATH, timeout=60)
    c.execute("PRAGMA journal_mode=WAL")
    c.executescript("""
    CREATE TABLE IF NOT EXISTS queries (
        pattern TEXT PRIMARY KEY, host TEXT, office TEXT,
        nrows INTEGER, done INTEGER DEFAULT 0, scanned_at REAL);
    CREATE TABLE IF NOT EXISTS captures (
        digest TEXT, timestamp TEXT, original TEXT, mimetype TEXT,
        statuscode TEXT, length INTEGER, host TEXT, office TEXT,
        ext TEXT, pil TEXT, era INTEGER,
        PRIMARY KEY (digest, original));
    CREATE INDEX IF NOT EXISTS ix_cap_office ON captures(office);
    CREATE INDEX IF NOT EXISTS ix_cap_era ON captures(era);
    CREATE TABLE IF NOT EXISTS files (
        digest TEXT PRIMARY KEY, original TEXT, timestamp TEXT,
        path TEXT, bytes INTEGER, ok INTEGER, error TEXT, fetched_at REAL);
    """)
    return c


_ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def safe_name(original):
    """Last path/query segment, reduced to something Windows will accept.

    Player-script URLs put the real filename after `?` or `,`
    (`getappsfile.php?in=audio_forecasts,LAXCAZ034.mp3`), so take the most
    specific-looking tail and then strip the reserved characters.
    """
    tail = urllib.parse.unquote(original)
    for sep in ("?", ","):
        if sep in tail:
            tail = tail.split(sep)[-1]
    tail = tail.rsplit("/", 1)[-1]
    tail = _ILLEGAL.sub("_", tail).strip(" .")
    return tail[:120] or "audio"


PIL_RE = re.compile(r"([A-Z]{3})([A-Z]{3})([A-Z0-9]{3})$")


def parse_pil(original):
    """`.../TOPHWOICT.mp3` -> 'TOPHWOICT'. None when it is not a PIL.

    A 9-character all-caps stem is the AFOS product identifier: 3-char issuing
    site, 3-char product category, 3-char location. That shape is what makes a
    file recoverable from the IEM archive as verbatim text.
    """
    stem = Path(urllib.parse.unquote(original)).stem
    return stem if PIL_RE.match(stem) else None


def enumerate_all(workers=6, force=False):
    c = db()
    todo = []
    have = {r[0] for r in c.execute("SELECT pattern FROM queries WHERE done=1")}
    for host, tmpl in SHAPES:
        for o in OFFICES:
            p = tmpl.format(o=o)
            if force or p not in have:
                todo.append((host, o, p))
    print(f"{len(todo)} CDX queries to run "
          f"({len(have)} already done, {len(SHAPES)} shapes x {len(OFFICES)} offices)")
    if not todo:
        return c

    lock = threading.Lock()

    def work(item):
        host, office, pattern = item
        return item, cdx_rows(pattern)

    n_hit = 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        it = ex.map(work, todo)
        for (host, office, pattern), rows in tqdm(
                it, total=len(todo), desc="CDX sweep", unit="q"):
            recs = []
            for r in rows:
                orig = r.get("original", "")
                ts = r.get("timestamp", "")
                try:
                    ln = int(r.get("length") or 0)
                except ValueError:
                    ln = 0
                recs.append((r.get("digest"), ts, orig, r.get("mimetype"),
                             r.get("statuscode"), ln, host, office,
                             Path(urllib.parse.urlparse(orig).path).suffix.lower(),
                             parse_pil(orig),
                             int(ts[:4]) if ts[:4].isdigit() else None))
            with lock:
                if recs:
                    c.executemany(
                        "INSERT OR IGNORE INTO captures VALUES "
                        "(?,?,?,?,?,?,?,?,?,?,?)", recs)
                c.execute("INSERT OR REPLACE INTO queries VALUES (?,?,?,?,1,?)",
                          (pattern, host, office, len(recs), time.time()))
                c.commit()
            if recs:
                n_hit += 1
    print(f"\n{n_hit} patterns returned audio")
    return c


# -------------------------------------------------------------- report ----
def report(c):
    # SWEEP COMPLETENESS FIRST. The enumerate run once exited non-zero from a
    # bug in this very function, AFTER every query had committed -- so the
    # exit code said "failed" while the data was complete. Query state is the
    # ground truth, not the process result.
    done, = c.execute("SELECT COUNT(*) FROM queries WHERE done=1").fetchone()
    expect = len(OFFICES) * len(SHAPES)
    print(f"\nsweep: {done}/{expect} queries recorded "
          + ("COMPLETE" if done >= expect else "** INCOMPLETE -- re-run "
                                               "`enumerate` to fill gaps **"))

    tot, = c.execute("SELECT COUNT(*) FROM captures").fetchone()
    print(f"{tot} distinct captures (unique by payload digest)\n")

    print("by host and extension")
    for h, e, n, b in c.execute(
            "SELECT host, ext, COUNT(*) AS n, SUM(length) AS b FROM captures "
            "WHERE statuscode='200' GROUP BY host, ext ORDER BY n DESC"):
        print(f"  {h:22s} {e:6s} {n:6d}  {(b or 0)/1e6:9.1f} MB")

    print("\nby era (CAPTURE year, NOT synthesis year)")
    for era, n in c.execute(
            "SELECT era, COUNT(*) FROM captures WHERE statuscode='200' "
            "GROUP BY era ORDER BY era"):
        if era and ERA_LO <= era <= ERA_HI:
            tag = "  <- CRS / Speechify window"
        elif era and era > ERA_HI:
            tag = "  x  post-CRS: BMH 'New Paul', not Tom"
        else:
            tag = "  x  pre-S4"
        print(f"  {era}  {n:6d}{tag}")

    print(f"\ntop offices (200-only, CRS era {ERA_LO}-{ERA_HI})")
    for o, n, w in c.execute(
            "SELECT office, COUNT(*), SUM(ext='.wav') FROM captures "
            "WHERE statuscode='200' AND era BETWEEN ? AND ? "
            "GROUP BY office ORDER BY COUNT(*) DESC LIMIT 25",
            (ERA_LO, ERA_HI)):
        print(f"  {o}  {n:5d} files ({w} wav)")

    pil, = c.execute("SELECT COUNT(*) FROM captures WHERE pil IS NOT NULL "
                     "AND statuscode='200'").fetchone()
    print(f"\n{pil} captures carry a parseable AFOS PIL "
          f"(-> recoverable verbatim text from IEM)")

    print(f"\nproduct categories (PIL chars 4-6), CRS era {ERA_LO}-{ERA_HI}")
    for cat, n in c.execute(
            "SELECT substr(pil,4,3) AS cat, COUNT(*) AS n FROM captures "
            "WHERE pil IS NOT NULL AND statuscode='200' "
            "AND era BETWEEN ? AND ? "
            "GROUP BY cat ORDER BY n DESC LIMIT 20", (ERA_LO, ERA_HI)):
        print(f"  {cat}  {n:5d}")


# --------------------------------------------------------------- fetch ----
def fetch(c, era=(ERA_LO, ERA_HI), wav_only=False, limit=None, workers=4):
    q = ("SELECT digest, original, timestamp, length, office, ext "
         "FROM captures WHERE statuscode='200' "
         "AND digest NOT IN (SELECT digest FROM files WHERE ok=1) ")
    args = []
    if era:
        q += "AND era BETWEEN ? AND ? "
        args += [era[0], era[1]]
    if wav_only:
        q += "AND ext='.wav' "
    # Biggest first: the long files carry the most usable speech per request.
    q += "ORDER BY length DESC"
    if limit:
        q += f" LIMIT {int(limit)}"
    rows = c.execute(q, args).fetchall()
    print(f"{len(rows)} files to fetch "
          f"({sum(r[3] or 0 for r in rows)/1e6:.0f} MB nominal)")
    if not rows:
        return

    lock = threading.Lock()

    def work(r):
        digest, original, ts, _ln, office, ext = r
        # ⚠ Some URLs are player scripts carrying the real filename in a query
        # string (`radio.php?pil=GTFZFPMT3.mp3`). `?`, `&`, `=`, `,` and `:`
        # are all illegal in Windows filenames and crash the whole fetch with
        # OSError 22 -- one bad URL took down a 771-file run.
        dest = OUT_ROOT / office / f"{ts}_{safe_name(original)}"
        try:
            if dest.exists() and dest.stat().st_size > 0:
                return (digest, original, ts, str(dest),
                        dest.stat().st_size, 1, None)
            dest.parent.mkdir(parents=True, exist_ok=True)
            body = _get(WB.format(ts=ts, url=original), timeout=300)
            if not body:
                return digest, original, ts, None, 0, 0, "fetch failed"
            # A Wayback error page is HTML, not audio. Cheap sanity gate --
            # Wayback serves those with HTTP 200, so status alone is no guard.
            if body[:5] in (b"<!DOC", b"<html") or len(body) < 2048:
                return digest, original, ts, None, len(body), 0, "not audio"
            tmp = dest.with_suffix(dest.suffix + ".part")
            tmp.write_bytes(body)
            os.replace(tmp, dest)
            return digest, original, ts, str(dest), len(body), 1, None
        except Exception as e:                              # noqa: BLE001
            # One unwritable name must not abort the other 770 downloads.
            return digest, original, ts, None, 0, 0, f"{type(e).__name__}: {e}"

    ok = 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for res in tqdm(ex.map(work, rows), total=len(rows),
                        desc="download", unit="file"):
            with lock:
                c.execute("INSERT OR REPLACE INTO files VALUES (?,?,?,?,?,?,?,?)",
                          (res[0], res[1], res[2], res[3], res[4], res[5],
                           res[6], time.time()))
                c.commit()
            ok += res[5]
    print(f"\n{ok}/{len(rows)} fetched into {OUT_ROOT}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["enumerate", "report", "fetch"])
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--era", type=int, nargs=2, default=[ERA_LO, ERA_HI])
    ap.add_argument("--all-eras", action="store_true")
    ap.add_argument("--wav-only", action="store_true")
    ap.add_argument("--limit", type=int)
    a = ap.parse_args()

    if a.cmd == "enumerate":
        c = enumerate_all(workers=a.workers, force=a.force)
        report(c)
    elif a.cmd == "report":
        report(db())
    else:
        fetch(db(), era=None if a.all_eras else tuple(a.era),
              wav_only=a.wav_only, limit=a.limit, workers=a.workers)
    return 0


if __name__ == "__main__":
    sys.exit(main())
