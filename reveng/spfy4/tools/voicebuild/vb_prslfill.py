#!/usr/bin/env python3
"""Fill the preselection table where the engine's fallback hands out a CROWD.

⭐⭐ THE DEFECT IS PRESELECTION, NOT THE WHITELIST. `vb_poolsize.py` over 30
general-prose lines:

    voice       slots   exact  1-sided  centre  pool med   p90    max
    jill        2,874   96.2%     0.0%    0.0%        36    94    325
    tom         2,874   96.2%     0.0%    0.0%        26    68    208
    crsmara2s   2,874   66.6%    27.3%    2.3%        18   305  8,767

The vendors NEVER leave the exact tier and their pools are bounded near 100.
Ours falls off it on 29.6% of prose slots, and the fallback group is a UNION,
so the DP is handed up to 8,767 candidates separated by target cost alone. The
join whitelist is a fixed budget per unit and cannot cover a cross product that
size -- which is why 59.9% of our prose splices are hash misses against jill's
1.7%, and why the p90 spectral jump at a splice is 13.3 against her 11.2.

⚠ THE FALLBACK IS NOT CONTEXT-FREE, and that is why this fills the OTHER side.
spfy_synth.c:3712 keeps the side that faces the neighbour: a FIRST half falls
back to (l, c, 92) and a SECOND half to (92, c, r). So the missing information
is always the far side, and a synthetic group is scored with the near side
weighted heavily and the far side breaking ties.

WHAT IS SYNTHESISED. For a context the corpus never recorded, take units of the
right half-phone class and rank them by how close their OWN recorded neighbours
are to the wanted ones, by phonetic features. That is strictly more information
than the fallback already uses: the union is "every unit some exact context
admits", this is the same set ordered and cut.

⚠ THE WIDE GROUPS ARE LEFT ALONE. `vb_prsl.with_fallbacks` builds them as the
union of the EXACT groups, so regenerating them after adding synthetic exact
keys would make the very pools this is trying to avoid even bigger. Only new
keys are added; nothing existing is touched.

    py vb_prslfill.py crsmara2s --report
    py vb_prslfill.py crsmara2s --out crsmara2f --cap 120 --keep 32
"""
import argparse
import json
import os
import shutil
import struct
import sys
from collections import Counter, defaultdict

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import DATA, REPO                # noqa: E402
import vb_vin as V                          # noqa: E402
import vb_listen as L                       # noqa: E402
import vb_prsl as P                         # noqa: E402
import vb_build1                            # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

HP = 92

# Feature table for the distance. Vowels: (height, backness, round, diph).
# Consonants: (manner, place, voice). Anything not listed falls to the max
# distance, which is the safe direction -- an unknown phone never looks like a
# good substitute.
VOW = {
    "aa": (0, 2, 0, 0), "ae": (0, 0, 0, 0), "ah": (1, 2, 0, 0),
    "ao": (1, 2, 1, 0), "aw": (0, 2, 1, 1), "ax": (1, 1, 0, 0),
    "ay": (0, 0, 0, 1), "eh": (1, 0, 0, 0), "er": (1, 1, 0, 0),
    "ey": (1, 0, 0, 1), "ih": (2, 0, 0, 0), "ix": (2, 1, 0, 0),
    "iy": (2, 0, 0, 0), "ow": (1, 2, 1, 1), "oy": (1, 2, 1, 1),
    "uh": (2, 2, 1, 0), "uw": (2, 2, 1, 0),
}
CON = {
    "b": ("stop", "lab", 1), "p": ("stop", "lab", 0),
    "d": ("stop", "alv", 1), "t": ("stop", "alv", 0),
    "g": ("stop", "vel", 1), "k": ("stop", "vel", 0),
    "dx": ("flap", "alv", 1),
    "ch": ("affr", "pal", 0), "jh": ("affr", "pal", 1),
    "f": ("fric", "lbd", 0), "v": ("fric", "lbd", 1),
    "th": ("fric", "den", 0), "dh": ("fric", "den", 1),
    "s": ("fric", "alv", 0), "z": ("fric", "alv", 1),
    "sh": ("fric", "pal", 0), "zh": ("fric", "pal", 1),
    "hh": ("fric", "glo", 0), "h": ("fric", "glo", 0),
    "m": ("nas", "lab", 1), "n": ("nas", "alv", 1),
    "ng": ("nas", "vel", 1), "en": ("nas", "alv", 1),
    "l": ("lat", "alv", 1), "el": ("lat", "alv", 1),
    "r": ("apr", "alv", 1), "w": ("apr", "lbv", 1), "y": ("apr", "pal", 1),
}
DMAX = 6.0


def phone_dist(a, b):
    if a == b:
        return 0.0
    if a == "pau" or b == "pau":
        return DMAX
    if a in VOW and b in VOW:
        x, y = VOW[a], VOW[b]
        return (abs(x[0] - y[0]) + abs(x[1] - y[1])
                + (x[2] != y[2]) + (x[3] != y[3]))
    if a in CON and b in CON:
        x, y = CON[a], CON[b]
        return (2.0 * (x[0] != y[0]) + (x[1] != y[1]) + (x[2] != y[2]))
    if (a in VOW) != (b in VOW):
        return 4.0
    return DMAX


def attested_contexts(names):
    """Triphones general English actually uses, from the FE lexicon.

    Word-internal triples come straight from each pronunciation. The edges
    need the neighbouring WORD, so they are formed from the set of word-final
    phones on the left and word-initial phones on the right -- plus pau, which
    is what a phrase edge gives.
    """
    lex = DATA / "vb_lex_fe.jsonl"
    if not lex.is_file():
        return None
    inner, heads, tails, firsts, lasts = set(), set(), set(), set(), set()
    n = 0
    with open(lex, encoding="utf-8") as f:
        for line in f:
            try:
                p = json.loads(line)["p"]
            except (ValueError, KeyError):
                continue
            p = [x for x in p if x in names]
            if not p:
                continue
            n += 1
            for i in range(1, len(p) - 1):
                inner.add((p[i - 1], p[i], p[i + 1]))
            firsts.add(p[0])
            lasts.add(p[-1])
            if len(p) >= 2:
                heads.add((p[0], p[1]))        # needs a left neighbour
                tails.add((p[-2], p[-1]))      # needs a right neighbour
            else:
                heads.add((p[0], None))
                tails.add((None, p[0]))
    left_ctx = lasts | {"pau"}
    right_ctx = firsts | {"pau"}
    out = set(inner)
    for b, c in heads:
        if c is None:
            for a in left_ctx:
                for d in right_ctx:
                    out.add((a, b, d))
        else:
            for a in left_ctx:
                out.add((a, b, c))
    for a, b in tails:
        if a is None:
            continue
        for c in right_ctx:
            out.add((a, b, c))
    print(f"  lexicon: {n:,} words -> {len(out):,} attested triphones "
          f"({len(inner):,} word-internal)")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("voice", nargs="?", default="crsmara2s")
    ap.add_argument("--out", default=None,
                    help="new voice NAME; the tree is copied first")
    ap.add_argument("--cap", type=int, default=120,
                    help="only fill a context whose fallback pool exceeds "
                         "this; jill's p90 pool is 94 and her max is 325")
    ap.add_argument("--keep", type=int, default=32,
                    help="candidates per synthetic group (jill's median "
                         "pool is 36)")
    ap.add_argument("--near", type=float, default=3.0,
                    help="weight on the side the fallback already keeps")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--all-contexts", action="store_true",
                    help="every (a,b,c) rather than the lexicon-attested set")
    a = ap.parse_args()

    d = L.VOICES[a.voice]
    riff = V.Riff(V.read_encoded(d / f"{a.voice}.vin"))
    ver, ud = V.unit_version(riff)
    stride = V.UNIT_LAYOUT[ver]["size"]
    n_units = len(ud) // stride
    raw = np.frombuffer(ud, dtype=np.uint8,
                        count=n_units * stride).reshape(n_units, stride)
    groups = dict(P.decode_prsl(riff.get(b"prsl")))
    idx = vb_build1.phone_index(riff.get(b"feat"))
    n_phones = max(idx.values()) + 1
    names = {i: nm for nm, i in idx.items()}
    print(f"{a.voice}: {n_units:,} units, {len(groups):,} prsl groups, "
          f"{n_phones} phones")

    # ---- each unit's own recorded context, from <voice>.keys -------------
    kp = d / f"{a.voice}.keys"
    if not kp.is_file():
        print(f"⛔ no {kp.name}: the per-unit context keys are what a "
              f"synthetic group is ranked with", file=sys.stderr)
        return 1
    key = np.fromfile(kp, dtype="<u4", count=n_units)
    u_l = (key // 10000) >> 1          # left PHONE of this unit
    u_c = ((key // 100) % 100)         # centre HALF-PHONE class
    u_r = (key % 100) >> 1             # right PHONE
    by_class = defaultdict(list)
    for u in range(n_units):
        by_class[int(u_c[u])].append(u)

    # phone distance table, once
    dist = np.full((n_phones + 1, n_phones + 1), DMAX, dtype=np.float32)
    for i in range(n_phones):
        for j in range(n_phones):
            dist[i, j] = phone_dist(names.get(i, "?"), names.get(j, "?"))

    # ---- which contexts to consider -------------------------------------
    if a.all_contexts:
        tri = {(names[x], names[y], names[z])
               for x in range(n_phones) for y in range(n_phones)
               for z in range(n_phones)
               if x in names and y in names and z in names}
    else:
        tri = attested_contexts(set(names.values()))
        if tri is None:
            print("no lexicon; use --all-contexts", file=sys.stderr)
            return 1
    pid = {nm: i for i, nm in names.items()}

    # ---- resolve each (context, side) and size its fallback --------------
    need = []
    tal = Counter()
    sizes = []
    for (an, bn, cn) in tri:
        aa, bb, cc = pid.get(an), pid.get(bn), pid.get(cn)
        if aa is None or bb is None or cc is None:
            continue
        for s in (0, 1):
            ck = (aa * 2 + s) * 10000 + (bb * 2 + s) * 100 + (cc * 2 + s)
            g = groups.get(ck)
            if g:
                tal["exact"] += 1
                sizes.append(len(g))
                continue
            if s:
                fb = groups.get(HP * 10000 + (bb * 2 + s) * 100 + (cc * 2 + s))
            else:
                fb = groups.get((aa * 2 + s) * 10000 + (bb * 2 + s) * 100 + HP)
            tier = "one-sided"
            if not fb:
                fb = groups.get(HP * 10000 + (bb * 2 + s) * 100 + HP)
                tier = "centre-only"
            if not fb:
                tal["empty"] += 1
                continue
            tal[tier] += 1
            sizes.append(len(fb))
            if len(fb) > a.cap:
                need.append((ck, aa, bb * 2 + s, cc, s, len(fb)))
    sz = np.array(sizes) if sizes else np.array([0])
    tot = sum(tal.values())
    print(f"  contexts considered {tot:,}: "
          + "  ".join(f"{k} {v:,} ({100.0 * v / tot:.1f}%)"
                      for k, v in tal.most_common()))
    print(f"  pool size over those contexts: median {np.median(sz):,.0f}  "
          f"p90 {np.percentile(sz, 90):,.0f}  max {sz.max():,}")
    print(f"  contexts whose pool exceeds --cap {a.cap}: {len(need):,}")
    est = len(need) * (8 + 4 * a.keep)
    print(f"  filling them at --keep {a.keep} adds ~{est / 1e6:.1f} MB of "
          f"prsl (jill's whole prsl is 6.5 MB)")
    if a.report:
        return 0
    if not a.out:
        print("pass --out NAME to write a new arm", file=sys.stderr)
        return 2
    if not need:
        print("nothing to fill")
        return 0

    # ---- synthesise ------------------------------------------------------
    # Rank by the distance of a unit's OWN recorded neighbours to the wanted
    # ones. The near side (the one the engine's fallback keeps) dominates;
    # the far side -- the information the fallback throws away -- breaks ties.
    new = {}
    for ck, aa, chp, cc, s, _n in need:
        pool = by_class.get(chp)
        if not pool:
            continue
        p = np.asarray(pool)
        dl = dist[u_l[p], aa]
        dr = dist[u_r[p], cc]
        if s == 0:
            score = a.near * dl + dr          # first half: left is near
        else:
            score = dl + a.near * dr          # second half: right is near
        k = min(a.keep, p.size)
        pick = p[np.argpartition(score, k - 1)[:k]]
        # ⚠ ascending uid, like every shipped group: the DP walks the pool in
        # order and an arbitrary order changes tie-breaks for no reason.
        new[ck] = sorted(int(x) for x in pick)

    merged = dict((k, list(v)) for k, v in groups.items())
    added = 0
    for k, v in new.items():
        if k not in merged:
            merged[k] = v
            added += 1
    blob = P.encode_prsl(sorted(merged.items()))
    print(f"  synthesised {added:,} groups -> prsl {len(riff.get(b'prsl')):,}"
          f" B -> {len(blob):,} B")

    outdir = REPO / "reveng" / "en-US" / a.out
    outdir.mkdir(parents=True, exist_ok=True)
    for ext, tag in (("vin", a.out), ("vcf", a.out), ("keys", a.out)):
        src = d / f"{a.voice}.{ext}"
        if src.is_file():
            shutil.copyfile(src, outdir / f"{tag}.{ext}")
    shutil.copyfile(d / f"{a.voice}8.vdb", outdir / f"{a.out}8.vdb")

    r2 = V.Riff(V.read_encoded(outdir / f"{a.out}.vin"))
    if not r2.set(b"prsl", blob):
        print("no prsl chunk to replace", file=sys.stderr)
        return 1
    out = r2.to_bytes()
    r2.declared = len(out) - 8
    V.write_encoded(outdir / f"{a.out}.vin", r2.to_bytes())

    # readback: the chunk must decode, and every candidate must be a real uid
    r3 = V.Riff(V.read_encoded(outdir / f"{a.out}.vin"))
    gs = P.decode_prsl(r3.get(b"prsl"))
    bad = sum(1 for _k, c in gs for u in c if u >= n_units)
    ks = [k for k, _ in gs]
    print(f"  readback: {len(gs):,} groups, "
          f"{sum(len(c) for _k, c in gs):,} candidates, "
          f"keys ascending {all(y > x for x, y in zip(ks, ks[1:]))}, "
          f"out-of-range uids {bad}")
    print(f"  wrote {outdir / (a.out + '.vin')} "
          f"({os.path.getsize(outdir / (a.out + '.vin')) / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
