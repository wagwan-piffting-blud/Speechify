"""Are the local Wayback files byte-identical to what NOAA actually served?

Verifiable with no network. The Wayback CDX index stores `digest` = the base32
SHA-1 of the ORIGINAL response payload. If sha1(local bytes) in base32 equals
the stored digest, the file on disk IS the bytes NOAA served -- not a Wayback
rewrite, not a re-encode, not something an intermediary touched.

That is the admissibility gate for the whole direct-material line of work. Two
corpora have already failed it in spirit: `NWS_Warning.mp3` carries CD-rip ID3
frames, and `examples/Direct NWR Audios` was edited before it reached us, which
is why its files have no metadata at all.

⚠ A MISMATCH IS NOT AUTOMATICALLY CORRUPTION. Wayback serves rewritten content
unless the capture URL carries the `id_` modifier
(`/web/<timestamp>id_/<url>`), so a file fetched without it may differ
legitimately. Either way it is INADMISSIBLE as original bytes and must be
re-fetched with `id_`.

    python wb_verify_bytes.py
    python wb_verify_bytes.py --write-manifest
"""
import argparse
import base64
import concurrent.futures as cf
import hashlib
import json
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

DB = Path(r"/home/wags/Documents/Speechify/reveng/spfy4/data/wayback.sqlite")
MANIFEST = DB.parent / "wb_bytes_verified.json"


def b32sha1(b):
    return base64.b32encode(hashlib.sha1(b).digest()).decode().rstrip("=")


def check(row):
    digest, original, ts, path, nbytes = row
    p = Path(path) if path else None
    if not p or not p.exists():
        return (digest, original, ts, path, "MISSING", None)
    try:
        b = p.read_bytes()
    except Exception as e:
        return (digest, original, ts, path, f"UNREADABLE {e}", None)
    got = b32sha1(b)
    ok = (got == digest)
    return (digest, original, ts, path,
            "OK" if ok else "DIGEST-MISMATCH", (got, len(b)))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--write-manifest", action="store_true")
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    c = sqlite3.connect(DB)
    rows = c.execute("select digest, original, timestamp, path, bytes "
                     "from files where ok=1 and path is not null").fetchall()
    print(f"{len(rows)} fetched files on record\n")

    res = []
    with cf.ThreadPoolExecutor(max_workers=24) as ex:
        res = list(ex.map(check, rows))

    st = Counter(r[4] for r in res)
    for k, v in st.most_common():
        print(f"  {k:<20s} {v}")

    okrows = [r for r in res if r[4] == "OK"]
    print(f"\n⭐ {len(okrows)}/{len(rows)} are BYTE-IDENTICAL to the payload "
          f"NOAA served.")

    bad = [r for r in res if r[4] == "DIGEST-MISMATCH"]
    if bad:
        print(f"\n{len(bad)} digest mismatches -- INADMISSIBLE as original "
              f"bytes, re-fetch with the id_ modifier:")
        for r in bad[:8]:
            print(f"  {Path(r[3]).name[:56]:<58s} recorded {r[0][:12]}.. "
                  f"got {r[5][0][:12]}..")
        if len(bad) > 8:
            print(f"  ... {len(bad) - 8} more")

    # What survived, by extension and by host -- this is the admissible corpus.
    ext = Counter(Path(r[3]).suffix.lower() for r in okrows)
    host = Counter(r[1].split("/")[2] for r in okrows)
    off = Counter(Path(r[3]).parent.name for r in okrows)
    print(f"\nADMISSIBLE CORPUS")
    print(f"  by extension: " + ", ".join(f"{k} {v}" for k, v in
                                          ext.most_common()))
    print(f"  by host     : " + ", ".join(f"{k} {v}" for k, v in
                                          host.most_common(6)))
    print(f"  offices     : {len(off)}  (top: " +
          ", ".join(f"{k} {v}" for k, v in off.most_common(8)) + ")")

    # Unfetched captures -- what a polite re-download would still add.
    have = {r[0] for r in res}
    todo = defaultdict(int)
    for dg, ext_, mt in c.execute(
            "select digest, ext, mimetype from captures "
            "where ext in ('.mp3','.wav')"):
        if dg not in have:
            todo[ext_] += 1
    print(f"\nNOT YET FETCHED: " +
          ", ".join(f"{k} {v}" for k, v in sorted(todo.items())) +
          f"  (total {sum(todo.values())})")
    print("  Re-fetch politely: Wayback is a third-party endpoint. Serial or "
          "2-3 workers,\n  backoff on 429/503, and ALWAYS the id_ modifier: "
          "/web/<timestamp>id_/<url>")

    if a.write_manifest:
        MANIFEST.write_text(json.dumps(
            [{"digest": r[0], "url": r[1], "timestamp": r[2], "path": r[3]}
             for r in okrows], indent=1), encoding="utf-8")
        print(f"\nmanifest -> {MANIFEST} ({len(okrows)} verified files)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
