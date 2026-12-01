#!/usr/bin/env python3
"""Record how well-founded each (audio, text) pairing is, in the texts table.

pick() takes max(entered <= capture), which assumes the server regenerated the
MP3 the moment the product landed. It does not: two of three captures checked
by ear were paired to the wrong issuance, and the lag spread (median 2.65h,
max 21h) shows the rule is unconstrained.

Rather than delete or "fix" those rows -- the right issuance is unknowable
without comparing content to audio -- label them, so nothing downstream can
treat an unverified pairing as matched by accident.

    pairing        forced   exactly one issuance was possible; safe
                   ambiguous  2+ were, and only the lag assumption chose
                   day_fallback  none cached that day; came from the previous
    n_candidates   how many issuances sat in the 24h before the capture

Idempotent: adds the columns only if absent, then rewrites the values.
"""
import json
import re
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from paths import (REPO, TOOLS, HERE, DATA, SCRATCH, CRS, BUILD,  # noqa: F401
                   SYNTH_EXE, ensure)

DATA = DATA
DBS = [DATA / "wayback.sqlite",
       CRS / r"wayback_by_speaker\wayback.sqlite"]


def listings():
    c = sqlite3.connect(DATA / "iem_cache.sqlite")
    out = {}
    for url, body in c.execute(
            "select url,body from cache where url like '%afos/list.json%'"):
        m = re.search(r"cccc=K?([A-Z]{3,4}).*date=(\d{4}-\d{2}-\d{2})", url)
        if not m:
            continue
        try:
            data = json.loads(body)
        except Exception:
            continue
        rows = data.get("data", data) if isinstance(data, dict) else data
        out[(m.group(1).lstrip("K"), m.group(2))] = [
            r for r in rows if isinstance(r, dict)]
    return out


def ensure_cols(c):
    cols = {r[1] for r in c.execute("PRAGMA table_info(texts)")}
    if "pairing" not in cols:
        c.execute("ALTER TABLE texts ADD COLUMN pairing TEXT")
    if "n_candidates" not in cols:
        c.execute("ALTER TABLE texts ADD COLUMN n_candidates INTEGER")


def main():
    idx = listings()
    for db_path in DBS:
        if not db_path.is_file():
            print(f"{db_path}: absent, skipping")
            continue
        c = sqlite3.connect(db_path)
        ensure_cols(c)
        rows = c.execute(
            "select digest,office,timestamp,pil from texts "
            "where status='ok'").fetchall()
        counts = {}
        for digest, office, ts, pil in rows:
            cap = datetime(int(ts[0:4]), int(ts[4:6]), int(ts[6:8]),
                           int(ts[8:10]), int(ts[10:12]), int(ts[12:14]),
                           tzinfo=timezone.utc)
            lo = cap - timedelta(hours=24)
            n = 0
            for day in {(cap - timedelta(days=1)).strftime("%Y-%m-%d"),
                        cap.strftime("%Y-%m-%d")}:
                for r in idx.get((office.upper(), day), []):
                    if r.get("pil") != pil:
                        continue
                    try:
                        e = datetime.fromisoformat(
                            r.get("entered", "").replace("Z", "+00:00"))
                    except ValueError:
                        continue
                    if lo <= e <= cap:
                        n += 1
            label = ("forced" if n == 1 else
                     "day_fallback" if n == 0 else "ambiguous")
            counts[label] = counts.get(label, 0) + 1
            c.execute("UPDATE texts SET pairing=?, n_candidates=? "
                      "WHERE digest=?", (label, n, digest))
        # Everything not resolved is not a pairing at all; say so explicitly
        # rather than leaving NULL, which reads as "not yet checked".
        c.execute("UPDATE texts SET pairing='no_text' "
                  "WHERE status!='ok' AND pairing IS NULL")
        c.commit()
        total = sum(counts.values())
        print(f"{db_path}")
        for k in ("forced", "ambiguous", "day_fallback"):
            if k in counts:
                print(f"    {k:13s} {counts[k]:4d}  "
                      f"({100.0 * counts[k] / total:5.1f}%)")
        n_other = c.execute(
            "select count(*) from texts where pairing='no_text'").fetchone()[0]
        print(f"    no_text       {n_other:4d}  (never resolved to a product)")
    print("\nDownstream: filter on pairing='forced' for matched-text work.")
    print("'ambiguous' is not wrong, it is UNCHECKED -- and 2 of 3 spot-checked")
    print("by ear were wrong, so treat it as unusable until content-verified.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
