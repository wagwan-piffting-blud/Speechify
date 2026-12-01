"""Mine the CRS SRT corpus for ARCHIVE-LOOKUP ANCHORS.

The reframe that makes this worth doing: **Whisper is unusable as synthesis
input but perfectly good as a SEARCH KEY.** We do not need its words to be
right, we need them right enough to identify WHICH archived NWS product a
recording is — and then we take the verbatim text from the archive
([[reference_nws_product_archive_ground_truth]]).

⚠ This does NOT reopen unit recovery from CRS audio. That block stands and is
not a channel-quality issue at all: SNR was measured UNCORRELATED with NCC
(86 dB scored worse than 15 dB), so a better harness cannot help
([[reference_cmvn_unit_recovery_fails]]). Different question, different
answer.

Anchors extracted per file, mirroring what pinned NWS_Warning:
  office     "National Weather Service in <X>"  -> the issuing WFO
  product    warning / watch / outlook / forecast type
  issue time "At 3.58 p.m." -> HHMM
  zone       CST vs CDT etc. NARROWS THE SEASON, which is most of the win:
             standard time means roughly Nov-Mar, daylight Mar-Nov
  counties   "<X> County" mentions -> the VTEC UGC set
  year       from the filename

A file with office + time + county + year is a strong lookup candidate.

    python crs_index.py [--limit N] [--workers N]
"""
import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from spfy4m.parallel import pmap, default_workers

SRT_ROOT = Path(r"/mnt/d/__crs/srt")
OUT = Path(__file__).resolve().parents[2] / "data" / "crs_index.json"

OFFICE_RE = re.compile(r"National Weather Service (?:in|at) ([A-Z][a-zA-Z .'-]{2,28}?)"
                       r"\s+(?:has|will)", re.I)
TIME_RE = re.compile(r"\bAt\s+(\d{1,2})[.:](\d{2})\s*([ap])\s*\.?\s*m", re.I)
ZONE_RE = re.compile(r"\b(Eastern|Central|Mountain|Pacific|Atlantic|Alaska|"
                     r"Hawaii)\s+(Standard|Daylight)\s+Time\b", re.I)
COUNTY_RE = re.compile(r"\b([A-Z][a-zA-Z']+(?:\s+[A-Z][a-zA-Z']+)?)\s+County\b")
PRODUCT_RE = re.compile(
    r"\b(tornado warning|severe thunderstorm warning|flash flood warning|"
    r"flood warning|special marine warning|winter storm warning|"
    r"hazardous weather outlook|severe weather statement)\b", re.I)
YEAR_RE = re.compile(r"(?:^|[_\-])((?:19|20)\d{2})(?:[_\-.]|$)")
# Second, independent clock: warnings state their own expiry. Two clocks that
# must BOTH agree is far more discriminating than one.
EXPIRE_RE = re.compile(r"\buntil\s+(\d{1,2})(?:[.:](\d{2}))?\s*([ap])\s*\.?\s*m",
                       re.I)
# Town-level names, much more specific than the county list.
LOCATIONS_RE = re.compile(r"locations impacted include(.{0,500}?)(?:\.\s|$)",
                          re.I | re.S)
# A real date in the filename ("..._2014-0611") -> the free validation set.
FNDATE_RE = re.compile(r"(20\d{2})-(\d{2})(\d{2})")


def scan(path):
    try:
        txt = path.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        return {"path": str(path), "error": repr(e)}
    # Strip SRT indices/timecodes and speaker tags -> plain words
    body = " ".join(l for l in txt.splitlines()
                    if l.strip() and "-->" not in l and not l.strip().isdigit())
    body = re.sub(r"\[[^\]]{0,20}\]", " ", body)

    m_off = OFFICE_RE.search(body)
    m_time = TIME_RE.search(body)
    m_zone = ZONE_RE.search(body)
    m_prod = PRODUCT_RE.search(body)
    m_year = YEAR_RE.search(path.stem)
    counties = sorted({c.strip() for c in COUNTY_RE.findall(body)})

    def to24(h, mm, ap):
        h = int(h)
        if ap.lower() == "p" and h != 12:
            h += 12
        if ap.lower() == "a" and h == 12:
            h = 0
        return f"{h:02d}{mm or '00'}"

    hhmm = to24(*m_time.groups()) if m_time else None
    m_exp = EXPIRE_RE.search(body)
    expire = to24(m_exp.group(1), m_exp.group(2), m_exp.group(3)) \
        if m_exp else None

    towns = []
    m_loc = LOCATIONS_RE.search(body)
    if m_loc:
        for chunk in re.split(r",|\band\b", m_loc.group(1)):
            t = re.sub(r"[^\w' -]", " ", chunk).strip()
            if 3 <= len(t) <= 28 and not t.isdigit():
                towns.append(t)
    m_fn = FNDATE_RE.search(path.stem)

    rec = {
        "file": path.name,
        "state": path.parent.name,
        "office": m_off.group(1).strip() if m_off else None,
        "product": m_prod.group(1).lower() if m_prod else None,
        "issue_hhmm_local": hhmm,
        "zone": (f"{m_zone.group(1)} {m_zone.group(2)}").title() if m_zone else None,
        "counties": counties[:8],
        "towns": towns[:14],
        "expire_hhmm_local": expire,
        "year": m_year.group(1) if m_year else None,
        # Ground truth from the filename, when present. NEVER fed into
        # matching -- it is the independent validation set.
        "true_date": (f"{m_fn.group(1)}-{m_fn.group(2)}-{m_fn.group(3)}"
                      if m_fn else None),
        "n_words": len(body.split()),
    }
    # Lookup strength: what IEM actually needs to disambiguate.
    score = sum([bool(rec["office"]), bool(rec["issue_hhmm_local"]),
                 bool(rec["counties"]), bool(rec["year"]),
                 bool(rec["product"])])
    rec["anchor_score"] = score
    rec["season_hint"] = ("Nov-Mar" if rec["zone"] and "Standard" in rec["zone"]
                          else "Mar-Nov" if rec["zone"] else None)
    return rec


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=default_workers())
    a = ap.parse_args()

    files = sorted(SRT_ROOT.rglob("*.srt"))
    if a.limit:
        files = files[:a.limit]
    print(f"scanning {len(files)} SRT files with {a.workers} workers")
    recs = [r for r in pmap(scan, files, workers=a.workers,
                            desc="indexing CRS SRTs", unit="srt")
            if isinstance(r, dict) and "error" not in r]

    strong = [r for r in recs if r["anchor_score"] >= 4]
    full = [r for r in recs if r["anchor_score"] == 5]
    print(f"\nparsed {len(recs)} files")
    print(f"  anchor_score 5 (office+time+county+year+product): {len(full)}")
    print(f"  anchor_score >=4 (likely enough to pin)         : {len(strong)}")
    print(f"  with an issue time                              : "
          f"{sum(1 for r in recs if r['issue_hhmm_local'])}")
    print(f"  with a named office                             : "
          f"{sum(1 for r in recs if r['office'])}")
    n_std = sum(1 for r in recs if r.get("season_hint") == "Nov-Mar")
    print(f"  with STANDARD time (narrows to ~Nov-Mar)        : {n_std}")

    print("\ntop offices by recoverable count:")
    for off, n in Counter(r["office"] for r in strong
                          if r["office"]).most_common(8):
        print(f"   {off:22s} {n}")
    print("\nsample strong candidates:")
    for r in strong[:6]:
        print(f"   {r['file'][:34]:34s} {str(r['office'])[:14]:14s} "
              f"{r['year']} {r['issue_hhmm_local']} {r['zone']} "
              f"{r['counties'][:2]}")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(recs, indent=1))
    print(f"\nwrote {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
