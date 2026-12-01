"""Build a BLIND listening set so the user can settle voice identity by ear.

Nothing measured so far bears on WHICH VOICE this audio is. Era brackets the
synthesiser; it does not identify it. The ear is the instrument here, and the
user is the one who can use it.

WHY BLIND
---------
The obvious design -- name the files by era -- tells the listener the answer
before they hear it. This project has already had conclusions survive because
they matched an expectation and die when a control was added
([[reference_fe_host_toggles_are_noops]],
[[reference_instrument_selfagreement_55pct]]). So filenames are opaque
(`sample_07.mp3`) and `KEY.md` holds the mapping. Open the key whenever you
like -- it is written at the same time -- but the ordering is shuffled so a
casual glance at the folder does not group the eras.

THE STRATA -- each one answers a different open question
--------------------------------------------------------
    A 2008-2010   early CRS window. Expected: S4 Tom.
    B 2011-2013   mid window, our densest coverage. Expected: S4 Tom.
    C 2014-2015   LATE CRS, closest to the BMH cutover. The stratum most
                  likely to be mislabelled by era alone.
    D 2004-2006   the LOX S3-era lead. UNKNOWN engine and voice; this is the
                  stratum with real information in it.
    E 2016-2017   NEGATIVE CONTROL. Expected NOT Tom (NeoSpeech "New Paul").
                  If these come back sounding like Tom, the 2015 cutoff is
                  wrong and so is everything filtered by it.

E is the part that makes this a test rather than a survey. A listening set
with no expected-negative cannot fail.

    python wb_listen.py [--per 3] [--out /home/wags/ctmp/spfy_listen_wayback]
"""
import argparse
import random
import shutil
import sqlite3
import sys
from pathlib import Path

from wb_harvest import DB_PATH, OUT_ROOT, WB, _get
from wb_text import stem_of

STRATA = [
    ("A", 2008, 2010, "early CRS window -- expected S4 Tom"),
    ("B", 2011, 2013, "mid window, densest coverage -- expected S4 Tom"),
    ("C", 2014, 2015, "LATE CRS, nearest the BMH cutover -- expected S4 Tom"),
    ("D", 2004, 2006, "LOX S3-era lead -- engine and voice UNKNOWN"),
    ("E", 2016, 2017, "NEGATIVE CONTROL -- expected NOT Tom (New Paul)"),
]


def pick(c, lo, hi, n, rng):
    """Longest-first candidates, spread across offices for variety."""
    rows = c.execute(
        "SELECT digest, timestamp, original, office, length, ext "
        "FROM captures WHERE statuscode='200' AND era BETWEEN ? AND ? "
        "AND length > 40000 ORDER BY length DESC LIMIT 400", (lo, hi)).fetchall()
    if not rows:
        return []
    by_office = {}
    for r in rows:
        by_office.setdefault(r[3], []).append(r)
    out, offices = [], sorted(by_office)
    rng.shuffle(offices)
    # Round-robin across offices so one chatty office cannot fill a stratum.
    i = 0
    while len(out) < n and any(by_office.values()):
        o = offices[i % len(offices)]
        if by_office.get(o):
            out.append(by_office[o].pop(0))
        i += 1
        if i > 4000:
            break
    return out[:n]


def local_copy(digest, ts, original, office):
    """Already downloaded? Wayback filenames are <timestamp>_<name>."""
    d = OUT_ROOT / (office or "_")
    if not d.exists():
        return None
    hit = next(d.glob(f"{ts}_*"), None)
    return hit if hit and hit.stat().st_size > 2048 else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--per", type=int, default=3)
    ap.add_argument("--out", default=r"/home/wags/ctmp/spfy_listen_wayback")
    ap.add_argument("--seed", type=int, default=20260806)
    a = ap.parse_args()

    rng = random.Random(a.seed)
    c = sqlite3.connect(DB_PATH)
    out = Path(a.out)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True, exist_ok=True)

    chosen = []
    for tag, lo, hi, why in STRATA:
        n = a.per + (2 if tag == "D" else 0)      # the informative stratum
        got = pick(c, lo, hi, n, rng)
        print(f"stratum {tag} ({lo}-{hi}): {len(got)}/{n} candidates")
        for r in got:
            chosen.append((tag, why, *r))

    rng.shuffle(chosen)
    rows = []
    for i, (tag, why, digest, ts, original, office, length, ext) in enumerate(
            chosen, 1):
        src = local_copy(digest, ts, original, office)
        name = f"sample_{i:02d}{ext if ext in ('.mp3', '.wav') else '.mp3'}"
        dest = out / name
        if src:
            shutil.copy2(src, dest)
            got = dest.stat().st_size
        else:
            body = _get(WB.format(ts=ts, url=original), timeout=300)
            if not body or body[:5] in (b"<!DOC", b"<html") or len(body) < 2048:
                print(f"  ! could not fetch {original}")
                continue
            dest.write_bytes(body)
            got = len(body)
        # Was the source text recovered for this file?
        txt = c.execute("SELECT status, chars, product_id FROM texts "
                        "WHERE digest=?", (digest,)).fetchone()
        rows.append({"name": name, "tag": tag, "why": why, "era": ts[:4],
                     "office": office, "stem": stem_of(original),
                     "bytes": got, "url": original, "ts": ts,
                     "text": (txt[0] if txt else "not attempted"),
                     "product": (txt[2] if txt and txt[0] == "ok" else "")})
        print(f"  {name}  {tag}  {ts[:8]}  {office:4s} {stem_of(original)}")

    key = [
        "# Listening set — KEY",
        "",
        "**Question: is this Speechify Tom, and is it the S4-era engine?**",
        "",
        "Filenames are deliberately opaque and the order is shuffled, so a",
        "glance at the folder does not group the eras. Nothing measured so far",
        "bears on voice identity — era brackets the synthesiser, it does not",
        "name it.",
        "",
        "## What each stratum is testing",
        "",
        "| tag | era | expectation |",
        "| --- | --- | --- |",
    ]
    for tag, lo, hi, why in STRATA:
        key.append(f"| {tag} | {lo}-{hi} | {why} |")
    key += [
        "",
        "**Stratum E is the control.** It should NOT be Tom. If it is, the",
        "2015 CRS cutoff is wrong and every era-filtered number downstream is",
        "wrong with it. **Stratum D is the one with real information** — the",
        "LOX 2004-2006 files whose engine and voice are genuinely unknown, and",
        "the office whose CRS dictionary we actually hold.",
        "",
        "## The mapping",
        "",
        "| file | stratum | era | office | product | size | source text |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in sorted(rows, key=lambda x: x["name"]):
        key.append(f"| {r['name']} | {r['tag']} | {r['era']} | {r['office']} "
                   f"| {r['stem']} | {r['bytes']/1000:.0f} kB | {r['text']} |")
    key += ["", "## Provenance", ""]
    for r in sorted(rows, key=lambda x: x["name"]):
        key.append(f"- `{r['name']}` — {r['url']}")
        key.append(f"  - captured {r['ts']}"
                   + (f", product `{r['product']}`" if r["product"] else ""))
    (out / "KEY.md").write_text("\n".join(key) + "\n", encoding="utf-8")

    print(f"\n{len(rows)} samples -> {out}")
    print(f"key: {out / 'KEY.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
