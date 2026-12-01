#!/usr/bin/env python3
"""Every unit id cut from a named WORD, so a bad word can be gated cheaply.

`--drop-words` lives in `vb_build1`, i.e. behind a full corpus rebuild. But the
gate itself only ever removes uids from the preselection pools and the anchor
lists, and both are VIN chunks — so the same effect is a patch, IF the uids can
be named. This names them.

    unit -> file_idx -> the VDB indx entry -> its stem and chunk start
         -> abs_ms in the source recording -> the word tier of its TextGrid

⚠ `local_pos` IS RELATIVE TO THE CHUNK, NOT THE RECORDING. A recording longer
than the builder's chunk length gets extra `indx` entries named `stem~k`, and
only the VDB index knows where chunk k began:

    abs_ms = (indx_offset[stem~k] - indx_offset[stem~0]) / 8 + local_pos

Getting that wrong does not error; it silently names the wrong words.

⚠ `file_idx` is a STORED_ID, not an indx position. Our own builds assign them
identically so direct indexing is right HERE and would be wrong for tom.

    py vb_worduids.py --voice donnaslim --words nanaimo,alki
    py vb_worduids.py --voice donnaslim --words-file ../../data/vb_bad_words.txt \
        --out ../../data/vb_drop_uids_donnaslim.json
"""
import argparse
import json
import os
import struct
import sys
from collections import Counter, defaultdict

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import REPO           # noqa: E402
import vb_vin as V               # noqa: E402
import vb_listen as L            # noqa: E402
from vb_slotsrc import tg_tiers  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

CORPUS = REPO / "reveng" / "en-US" / "donnart" / "output"
BPMS = 8


def read_words(path):
    """One word per LINE, '#' comments skipped as LINES.

    ⚠ `open(f).read().split()` plus "skip tokens starting with #" turns header
    prose into entries. That bug has been made twice in this tree: once it
    produced 25 bogus target words, once it gated 20,688 units on words like
    "the"."""
    out = []
    for line in open(path, encoding="utf-8").read().splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        out.extend(w.lower() for w in s.split())
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", default="donnaslim")
    ap.add_argument("--words", default=None)
    ap.add_argument("--words-file", default=None)
    ap.add_argument("--tg", default=str(CORPUS / "audio_tg_sfix3"))
    ap.add_argument("--out", default=None)
    a = ap.parse_args()

    want = set()
    if a.words:
        want.update(w.strip().lower() for w in a.words.split(",") if w.strip())
    if a.words_file:
        want.update(read_words(a.words_file))
    if not want:
        print("pass --words or --words-file")
        return 2
    print(f"{len(want)} word(s): {', '.join(sorted(want))}")

    d = L.VOICES[a.voice]
    riff = V.Riff(V.read_encoded(d / f"{a.voice}.vin"))
    ver, ud = V.unit_version(riff)
    lay = V.UNIT_LAYOUT[ver]
    stride = lay["size"]
    n = len(ud) // stride
    raw = np.frombuffer(ud, dtype=np.uint8, count=n * stride).reshape(n, stride)
    off = dict((f[0], f[1]) for f in V.UNIT_FIELDS[ver])
    fi = (raw[:, off["file_idx"]].astype(np.int64)
          | (raw[:, off["file_idx"] + 1].astype(np.int64) << 8))
    lp = (raw[:, off["local_pos"]].astype(np.int64)
          | (raw[:, off["local_pos"] + 1].astype(np.int64) << 8))

    vdb = V.Riff(V.read_encoded(d / f"{a.voice}8.vdb"))
    ix = vdb.get(b"indx")
    cnt = struct.unpack_from("<I", ix, 0)[0]
    p, ents = 4, []
    for _ in range(cnt):
        o = struct.unpack_from("<I", ix, p)[0]
        p += 4
        nl = struct.unpack_from("<H", ix, p)[0]
        p += 2
        nm = ix[p:p + nl].decode("latin-1", "replace")
        p += nl
        ents.append((o, nm))
    base = {}
    for o, nm in ents:
        stem = nm.split("~")[0]
        if stem and (stem not in base or o < base[stem]):
            base[stem] = o
    print(f"  {len(ents):,} indx entries over {len(base):,} recordings")

    from pathlib import Path
    tgd = Path(a.tg)
    cache = {}
    hits = defaultdict(list)
    seen_words = Counter()
    n_no_tg = 0
    for u in range(n):
        f = int(fi[u])
        if f >= len(ents):
            continue
        o, nm = ents[f]
        stem = nm.split("~")[0]
        if stem not in cache:
            t = tg_tiers(tgd / f"{stem}.TextGrid")
            cache[stem] = t.get("words", []) if t else []
        wrows = cache[stem]
        if not wrows:
            n_no_tg += 1
            continue
        abs_ms = (o - base[stem]) / BPMS + int(lp[u])
        t = abs_ms / 1000.0
        for wa, wb, wt in wrows:
            if wa <= t < wb:
                w = wt.strip().lower()
                if w in want:
                    hits[w].append(u)
                    seen_words[w] += 1
                break

    print(f"  {n_no_tg:,} units had no TextGrid (converted renders etc.)")
    total = sorted({u for v in hits.values() for u in v})
    for w in sorted(want):
        print(f"    {w:<16s} {len(hits.get(w, [])):>6,d} units")
    print(f"  {len(total):,} uids total "
          f"({100.0 * len(total) / max(n, 1):.3f}% of the inventory)")

    if a.out:
        json.dump({"_note": "uids cut from words no dictionary check can "
                            "reach; see vb_bad_words.txt and vb_worduids.py",
                   "voice": a.voice,
                   "words": sorted(want),
                   "per_word": {k: len(v) for k, v in hits.items()},
                   "uids": total},
                  open(a.out, "w", encoding="utf-8"), indent=1)
        print(f"\n-> {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
