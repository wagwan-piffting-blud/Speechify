#!/usr/bin/env python3
"""Derive the vendors' preselection ADMISSION rule, then apply it to our voice.

`vb_hpcoverage.py` established the gap: tom and jill admit each unit into 5-6
exact contexts, we admit each into exactly 1.0, so our pools are a median of 1
candidate where theirs are 4-5. That is a build rule we never had, not a
shortage of audio.

The rule's shape is already known: the CENTRE half-phone is constant across a
unit's contexts (100%), while the neighbours vary. So the rule is a relation

    own neighbour phone  ->  the neighbour phones whose contexts still admit it

and this measures that relation directly, as a matrix, from voices that have
it.

⚠ THE CONTROL IS "IS A UNIT ADMITTED TO ITS OWN CONTEXT?" A unit's own context
is recoverable from its record: `phone_ctx[1]`/`phone_ctx[2]` are its
immediate neighbours (LABL space, so they need `labl_to_feat`), the centre and
side come from the keys it appears under. If the key built from those is not
among its admitted keys for ~100% of units, the decoding is wrong and every
matrix below it is noise.

    py vb_prslrule.py --derive tom,jill
    py vb_prslrule.py --derive tom,jill --out ../../data/vb_prsl_rule.json
"""
import argparse
import json
import os
import sys
from collections import defaultdict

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

WIDE = 92


def load(voice):
    d = L.VOICES[voice]
    riff = V.Riff(V.read_encoded(d / f"{voice}.vin"))
    ver, ud = V.unit_version(riff)
    lay = V.UNIT_LAYOUT[ver]
    stride = lay["size"]
    n = len(ud) // stride
    raw = np.frombuffer(ud, dtype=np.uint8, count=n * stride).reshape(n, stride)
    off = dict((f[0], f[1]) for f in V.UNIT_FIELDS[ver])
    names = {i: nm for nm, i in
             vb_build1.phone_index(riff.get(b"feat")).items()}
    l2f = P.labl_to_feat(riff)
    return riff, raw, off, names, l2f, n


def invert(riff):
    """uid -> [(l, c, r)] over EXACT groups only."""
    inv = defaultdict(list)
    for key, cands in P.decode_prsl(riff.get(b"prsl")):
        lo, ce, ri = key // 10000, (key // 100) % 100, key % 100
        if lo >= WIDE or ri >= WIDE:
            continue
        for u in cands:
            inv[u].append((lo, ce, ri))
    return inv


def derive(voice):
    riff, raw, off, names, l2f, n = load(voice)
    inv = invert(riff)
    ctxb = raw[:, off["phone_ctx"]:off["phone_ctx"] + 4]

    own_ok = own_tot = 0
    ml = defaultdict(lambda: defaultdict(int))   # own left hp -> admitted left
    mr = defaultdict(lambda: defaultdict(int))
    for u, keys in inv.items():
        if u >= n:
            continue
        cs = {k[1] for k in keys}
        if len(cs) != 1:
            continue
        c = next(iter(cs))
        side = c & 1
        lf = l2f.get(int(ctxb[u, 1]))
        rf = l2f.get(int(ctxb[u, 2]))
        if lf is None or rf is None:
            continue
        own_l, own_r = lf * 2 + side, rf * 2 + side
        own_tot += 1
        if (own_l, c, own_r) in keys:
            own_ok += 1
        for (kl, _kc, kr) in keys:
            ml[own_l][kl] += 1
            mr[own_r][kr] += 1
    rate = own_ok / max(own_tot, 1)
    print(f"\n{voice}: {own_tot:,} units decoded; admitted to their OWN "
          f"context {rate:.1%}")
    if rate < 0.90:
        print("  ⛔ the decoding is wrong — do not read the matrices below")
    return names, ml, mr, rate


def summarise(tag, m, names, top=6):
    """For each own-neighbour, which neighbours admit it (share of postings)."""
    out = {}
    for own, row in m.items():
        tot = sum(row.values())
        if tot < 200:
            continue
        items = sorted(row.items(), key=lambda kv: -kv[1])
        self_share = row.get(own, 0) / tot
        out[own] = {"tot": tot, "self": self_share,
                    "top": [(k, v / tot) for k, v in items[:top]]}
    sel = sorted(out.items(), key=lambda kv: -kv[1]["tot"])[:6]
    print(f"  {tag}: {len(out)} own-classes with >=200 postings")
    for own, d in sel:
        nm = f"{names.get(own // 2, '?')}.{own % 2}"
        lst = ", ".join(f"{names.get(k // 2, '?')}.{k % 2} {p:.0%}"
                        for k, p in d["top"])
        print(f"    own {nm:<7s} self {d['self']:.0%}  ->  {lst}")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--derive", default="tom,jill")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()

    agg_l = defaultdict(lambda: defaultdict(int))
    agg_r = defaultdict(lambda: defaultdict(int))
    names = {}
    for v in [s.strip() for s in a.derive.split(",") if s.strip()]:
        nm, ml, mr, rate = derive(v)
        if rate < 0.90:
            continue
        names = nm or names
        for own, row in ml.items():
            for k, c in row.items():
                agg_l[own][k] += c
        for own, row in mr.items():
            for k, c in row.items():
                agg_r[own][k] += c

    if not agg_l:
        print("\nnothing usable derived")
        return 1
    print("\nADMISSION, pooled over the vendors:")
    ol = summarise("LEFT ", agg_l, names)
    orr = summarise("RIGHT", agg_r, names)

    if a.out:
        json.dump({"_note": "own neighbour half-phone -> admitted neighbour "
                            "half-phones with posting share; see vb_prslrule",
                   "left": {str(k): {str(x): y for x, y in v["top"]}
                            for k, v in ol.items()},
                   "right": {str(k): {str(x): y for x, y in v["top"]}
                             for k, v in orr.items()}},
                  open(a.out, "w", encoding="utf-8"), indent=1)
        print(f"\n-> {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
