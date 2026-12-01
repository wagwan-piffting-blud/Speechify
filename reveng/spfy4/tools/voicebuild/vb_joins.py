#!/usr/bin/env python3
"""Classify every join on the CHOSEN path, per `dag_join_cb`.

`vb_gate.py` measures F0. It cannot hear a seam. This measures the thing that
CAUSES a seam: how often the selected path had to make a join the voice's own
`hash` chunk does not whitelist.

    same_rec   curr_uid == prev_uid + 1 and curr.flag_b   -> cost 0
    hash_hit   the pair is in the whitelist               -> stored cost
    MISS       neither                                    -> MISSING_JOIN_COST

⚠ A miss is not merely expensive, it is 1000.0 -- the engine treats absence as
near-forbidden and takes it only because something must be chosen. The miss
RATE is therefore an upper bound on how much of a render is running on joins
nobody costed, and comparing it against the vendor voice on identical text is
what makes the number mean anything. Vendor Jill is the ceiling here, not 0:
she misses too.

Path classification follows `spfy_synth.c:1855-1917` exactly. Within an anchor
span the units are contiguous, and at a span boundary the DP's join key is
`span_end`, which IS the previous pick -- so reading consecutive picks is
faithful for leaf and anchor slots alike.

    python vb_joins.py --n 40
    python vb_joins.py --voices jill,jillrt --hard
"""
import argparse
import json
import os
import struct
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import BUILD, DATA, REPO  # noqa: E402
import vb_vin as V  # noqa: E402
import vb_hash as H  # noqa: E402
import vb_listen as L  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

SYNTH = BUILD / "src" / "cli" / "spfy_synth.exe"


def load_voice(name):
    """(flag_b array, {right: {left: cost}}) for one voice."""
    d = L.VOICES[name]
    r = V.Riff(V.read_encoded(d / f"{name}.vin"))
    ver, data = V.unit_version(r)
    lay = V.UNIT_LAYOUT[ver]
    stride = lay["size"]
    n = len(data) // stride
    raw = np.frombuffer(data, dtype=np.uint8, count=n * stride).reshape(n, stride)
    fb_off = dict((f[0], f[1]) for f in V.UNIT_FIELDS[ver])["flag_b"]
    flag_b = raw[:, fb_off].copy()

    blob = r.get(b"hash")
    if blob is None:
        return flag_b, {}
    n_rows, n_cells, rows, cells = H.decode_hash(blob)
    left, right, _cost = H.extract_pairs(n_rows, n_cells, rows, cells, n)
    hs = set(zip(left.tolist(), right.tolist()))
    return flag_b, hs


def picks_for(voice, text):
    """Ordered [(phrase, slot, uid)] the DP actually chose."""
    d = L.VOICES[voice]
    fd, dump = tempfile.mkstemp(suffix=".ndjson", prefix="vb_joins_")
    os.close(fd)
    fd, wav = tempfile.mkstemp(suffix=".wav", prefix="vb_joins_")
    os.close(fd)
    env = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    env["SPFY_UID_DUMP"] = dump
    try:
        p = subprocess.run(
            [str(SYNTH), str(d / f"{voice}.vin"), str(d / f"{voice}8.vdb"),
             str(d / f"{voice}.vcf"), text, wav],
            capture_output=True, text=True, env=env, timeout=300)
        if p.returncode != 0:
            return None
        out = []
        with open(dump, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if '"pick"' not in line:
                    continue
                try:
                    j = json.loads(line)
                except ValueError:
                    continue
                if j.get("t") == "pick" and j.get("uid", -1) >= 0:
                    out.append((j["phrase"], j["slot"], j["uid"]))
        out.sort(key=lambda x: (x[0], x[1]))
        return out
    finally:
        for p_ in (dump, wav):
            try:
                os.unlink(p_)
            except OSError:
                pass


def classify(picks, flag_b, hs):
    """(same_rec, hash_hit, miss) counts over consecutive picks per phrase."""
    same = hit = miss = 0
    for i in range(1, len(picks)):
        ph0, _s0, prev = picks[i - 1]
        ph1, _s1, curr = picks[i]
        if ph0 != ph1:
            continue                      # phrase boundary is not a join
        if curr == prev + 1 and curr > 0 and curr < len(flag_b) \
                and flag_b[curr]:
            same += 1
        elif (prev, curr) in hs:
            hit += 1
        else:
            miss += 1
    return same, hit, miss


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--hard", action="store_true")
    ap.add_argument("--voices", default="jill,jillrt")
    ap.add_argument("--workers", type=int, default=min(20, os.cpu_count() or 4))
    ap.add_argument("--worst", type=int, default=5,
                    help="show the N lines with the highest miss rate")
    a = ap.parse_args()

    voices = [v.strip() for v in a.voices.split(",") if v.strip()]
    if a.hard:
        picks_txt = L.HARD[:a.n]
    else:
        rows = json.loads(
            (DATA / "vb_corpus.json").read_text(encoding="utf-8"))["rows"]
        sel = set(json.loads(
            (DATA / "vb_selection.json").read_text(encoding="utf-8"))["ids"])
        held = [r for r in rows
                if r["source"] == "existing" and r["id"] not in sel
                and 6 <= len(r["text"].split()) <= 22]
        rnd = __import__("random").Random(4242)
        picks_txt = [r["text"] for r in rnd.sample(held, min(a.n, len(held)))]

    print(f"{len(picks_txt)} lines, {' vs '.join(voices)}\n")
    tables = {v: load_voice(v) for v in voices}
    for v in voices:
        fb, hs = tables[v]
        print(f"  {v:<8s} {len(fb):,} units, {len(hs):,} whitelisted pairs")

    per_voice = {}
    for v in voices:
        fb, hs = tables[v]
        with ThreadPoolExecutor(max_workers=a.workers) as ex:
            allp = list(ex.map(lambda t: picks_for(v, t), picks_txt))
        rows_ = []
        for t, pk in zip(picks_txt, allp):
            if not pk:
                continue
            s, h, m = classify(pk, fb, hs)
            tot = s + h + m
            if tot:
                rows_.append((m / tot, s, h, m, tot, t))
        per_voice[v] = rows_

    print(f"\n  {'voice':<8s} {'lines':>5s} {'joins':>7s} {'same_rec':>9s} "
          f"{'hash_hit':>9s} {'MISS':>9s} {'miss rate':>10s}")
    for v in voices:
        rs = per_voice[v]
        if not rs:
            continue
        S = sum(r[1] for r in rs)
        Hh = sum(r[2] for r in rs)
        M = sum(r[3] for r in rs)
        T = S + Hh + M
        print(f"  {v:<8s} {len(rs):5d} {T:7,d} {S:9,d} {Hh:9,d} {M:9,d} "
              f"{100.0*M/max(T,1):9.2f}%")

    if len(voices) == 2 and all(per_voice[v] for v in voices):
        a_, b_ = per_voice[voices[0]], per_voice[voices[1]]
        ma = 100.0 * sum(r[3] for r in a_) / max(sum(r[4] for r in a_), 1)
        mb = 100.0 * sum(r[3] for r in b_) / max(sum(r[4] for r in b_), 1)
        print(f"\n  {voices[1]} miss rate is {mb/max(ma,1e-9):.2f}x "
              f"{voices[0]}'s ({mb:.2f}% vs {ma:.2f}%)")

    for v in voices:
        rs = sorted(per_voice[v], reverse=True)[:a.worst]
        if not rs:
            continue
        print(f"\n  worst {v}:")
        for rate, s, h, m, tot, t in rs:
            print(f"    {100*rate:5.1f}%  {m:3d}/{tot:3d} miss   {t[:58]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
