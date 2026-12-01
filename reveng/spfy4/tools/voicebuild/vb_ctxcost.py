#!/usr/bin/env python3
"""Derive what `context_cost` MEANS, from the shipped voices alone.

It is a real term: the loader puts disk byte 28 at mem+0x17
(`FUN_08e857a0`) and the per-candidate scorer adds
`mem[0x17] * cfg[0x38] * _DAT_08e98580` to the target cost
(`FUN_08e88de0`). We ship 100% zeros; tom is 36.4% non-zero and jill 44.0%,
values 0..100.

⛔ THE BUILD TOOL DOES NOT EXIST TO BE READ. SpeechWorks' voice builder was
internal and never shipped, so this is derived the way the prsl admission rule
was: measure what separates the non-zero units in a voice known to be good.

Prints the value histogram first -- a field with a handful of discrete values
is a CODE and wants a different explanation from one spread over 0..100 -- then
the clear-rate of each candidate predictor.

    py vb_ctxcost.py --voices tom,jill
"""
import argparse
import os
import sys
from collections import Counter

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

import vb_vin as V      # noqa: E402
import vb_listen as L   # noqa: E402
import vb_prsl as P     # noqa: E402
import vb_build1        # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def load(voice):
    d = L.VOICES[voice]
    riff = V.Riff(V.read_encoded(d / f"{voice}.vin"))
    ver, ud = V.unit_version(riff)
    stride = V.UNIT_LAYOUT[ver]["size"]
    n = len(ud) // stride
    raw = np.frombuffer(ud, dtype=np.uint8, count=n * stride).reshape(n, stride)
    off = dict((f[0], f[1]) for f in V.UNIT_FIELDS[ver])
    g = {k: raw[:, off[k]].astype(np.int32)
         for k in ("phone_center", "is_first_half", "flag_b", "context_cost",
                   "f0_start", "f0_end", "f0_mid", "f0_context",
                   "sp_syl_in_phrase", "sp_syl_type", "sp_word_in_phrase",
                   "sp_syl_in_word")}
    g["ctx"] = raw[:, off["phone_ctx"]:off["phone_ctx"] + 4].astype(np.int32)
    for k in ("file_idx", "local_pos", "dur_like"):
        g[k] = (raw[:, off[k]].astype(np.int64)
                | (raw[:, off[k] + 1].astype(np.int64) << 8))
    names = {i: nm for nm, i in
             vb_build1.phone_index(riff.get(b"feat")).items()}
    l2f = P.labl_to_feat(riff)
    g["name"] = ({l: names.get(f, f"?{f}") for l, f in l2f.items()}
                 if l2f else names)
    g["n"] = n
    return g


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voices", default="tom,jill")
    ap.add_argument("--top", type=int, default=14)
    a = ap.parse_args()

    for voice in [s.strip() for s in a.voices.split(",") if s.strip()]:
        if voice not in L.VOICES:
            continue
        g = load(voice)
        cc = g["context_cost"]
        n = g["n"]
        nz = cc > 0
        print(f"\n{'=' * 64}\n{voice}: {n:,} units, "
              f"context_cost non-zero {int(nz.sum()):,} "
              f"({100.0 * nz.mean():.1f}%)")
        h = Counter(cc.tolist())
        print("  value histogram (top 12):")
        for v, c in h.most_common(12):
            print(f"      {v:>4d}  {c:>8,d}  {100.0 * c / n:5.2f}%")
        print(f"  distinct values: {len(h)}   "
              f"non-zero range {int(cc[nz].min()) if nz.any() else 0}"
              f"..{int(cc.max())}")

        # ⚠ A PREDICTOR IS ONLY INTERESTING IF IT SEPARATES. Base rate is
        # printed beside every cell so a "high" rate that merely matches the
        # base rate is visibly nothing.
        base = float(nz.mean())
        print(f"\n  base non-zero rate {100.0 * base:.1f}% — "
              f"a predictor must beat this to mean anything")

        fi, lp, dur = g["file_idx"], g["local_pos"], g["dur_like"]
        head = np.zeros(n, dtype=bool)
        head[0] = True
        head[1:] = fi[1:] != fi[:-1]
        tail = np.zeros(n, dtype=bool)
        tail[-1] = True
        tail[:-1] = fi[1:] != fi[:-1]
        abut = np.zeros(n, dtype=bool)
        abut[1:] = (fi[1:] == fi[:-1]) & (lp[:-1] + dur[:-1] == lp[1:])
        # does the stored left-context match the previous phone actually there?
        ctxok = np.zeros(n, dtype=bool)
        ctxok[2:] = (fi[2:] == fi[:-2]) & (g["ctx"][2:, 1]
                                           == g["phone_center"][:-2])
        tests = [
            ("recording head", head),
            ("recording tail", tail),
            ("interior, non-abutting (a GAP)", (~head) & (~abut)),
            ("flag_b cleared", g["flag_b"] == 0),
            ("first half", g["is_first_half"] == 1),
            ("f0_mid == 0 (absent)", g["f0_mid"] == 0),
            ("stored left ctx != real neighbour", (~ctxok) & (~head)),
            ("dur_like below 25 ms", dur < 25),
            ("dur_like above 120 ms", dur > 120),
        ]
        print("  predictor                             n      non-zero%")
        for nm, m in tests:
            if int(m.sum()) == 0:
                continue
            r = float(nz[m].mean())
            flag = ""
            if r > base * 1.6 or r < base * 0.4:
                flag = "   <- separates"
            print(f"    {nm:<34s} {int(m.sum()):>9,d}  {100.0 * r:6.1f}%{flag}")

        rows = []
        for p in np.unique(g["phone_center"]):
            m = g["phone_center"] == p
            if int(m.sum()) >= 300:
                rows.append((float(nz[m].mean()),
                             g["name"].get(int(p), str(p)), int(m.sum())))
        rows.sort(reverse=True)
        print("  by phone, highest non-zero rate:")
        for r, nm, c in rows[:a.top]:
            print(f"      {nm:<6s} {100.0 * r:5.1f}%  n={c:,}")
        print("  lowest:")
        for r, nm, c in rows[-5:]:
            print(f"      {nm:<6s} {100.0 * r:5.1f}%  n={c:,}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
