#!/usr/bin/env python3
"""Coverage of every HALF-PHONE class, read from the chunk the engine queries.

"international" was not short because `el` is rare — the class has 918 units
and the pool reaches 100 ms ones. It was short because the DP had **2**
candidates in the CONTEXT that word needs. So counting units per phone answers
the wrong question. The engine preselects on `prsl`, whose group key is

    key = left_hp * 10000 + centre_hp * 100 + right_hp        (hp = feat*2+side)

so this reports, per centre half-phone: how many CONTEXTS exist for it and how
many units are reachable through them, beside the vendor's own numbers.

⚠ TWO DIFFERENT KINDS OF THIN, AND THEY NEED DIFFERENT FIXES:
    MISSING      no units at all -> every request falls through to the
                 (92,c,92) wide group or to error 7059 silence
    THIN POOLS   plenty of units, few per context -> the DP has nothing to
                 choose between and any defect in the one candidate is heard
                 every time that context occurs

⚠ jill IS THE SCALE, NOT A TARGET. She is a different speaker with a different
corpus; a class where she also has 3 units is not a hole in ours.

    py vb_hpcoverage.py --voices jill,crsmara2
    py vb_hpcoverage.py --voices jill,crsmara2 --worst 30
"""
import argparse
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

WIDE = 92          # the (92, c, 92) fallback marker


def scan(voice):
    d = L.VOICES[voice]
    riff = V.Riff(V.read_encoded(d / f"{voice}.vin"))
    ver, ud = V.unit_version(riff)
    lay = V.UNIT_LAYOUT[ver]
    stride = lay["size"]
    n = len(ud) // stride
    raw = np.frombuffer(ud, dtype=np.uint8, count=n * stride).reshape(n, stride)
    off = dict((f[0], f[1]) for f in V.UNIT_FIELDS[ver])
    dl = (raw[:, off["dur_like"]].astype(np.int64)
          | (raw[:, off["dur_like"] + 1].astype(np.int64) << 8))

    names = {i: nm for nm, i in
             vb_build1.phone_index(riff.get(b"feat")).items()}
    blob = riff.get(b"prsl")
    ctx = defaultdict(int)          # centre hp -> n exact contexts
    units = defaultdict(set)        # centre hp -> distinct reachable uids
    wide = defaultdict(set)         # centre hp -> uids via the wide group
    # ⚠ THE NUMBER THAT MATTERS IS THE POOL SIZE PER CONTEXT, not distinct
    # units over contexts. Units recur across contexts, so the latter came out
    # BELOW 1 for jill and ranked classes by how much her units are reused.
    # "international" was a 2-CANDIDATE pool; that is this list.
    pool = defaultdict(list)
    for key, cands in P.decode_prsl(blob):
        lo = key // 10000
        ce = (key // 100) % 100
        ri = key % 100
        # ⚠ ONE-SIDED GROUPS ARE UNIONS, NOT CONTEXTS. `with_fallbacks` builds
        # (l,c,92) and (92,c,r) as the union of the exact groups they
        # generalise, so counting them as contexts inflates postings and
        # skews the mean pool ABOVE the vendor's while the median stays below
        # it. Exact means BOTH sides real.
        if lo >= WIDE or ri >= WIDE:
            wide[ce].update(cands)
            continue
        ctx[ce] += 1
        units[ce].update(cands)
        pool[ce].append(len(cands))
    return names, ctx, units, wide, dl, n, pool


def admission(voice, names, sample=4000):
    """Which exact keys contain one unit, and what do they have in common?

    Ours contains each unit ONCE by construction. The vendors put each in ~5-6,
    so their preselection admits a unit into contexts that are not its own —
    that is where their pool depth comes from, and it is a build rule we do not
    have. This characterises it before anyone tries to guess it."""
    d = L.VOICES[voice]
    riff = V.Riff(V.read_encoded(d / f"{voice}.vin"))
    inv = defaultdict(list)
    for key, cands in P.decode_prsl(riff.get(b"prsl")):
        lo, ce, ri = key // 10000, (key // 100) % 100, key % 100
        if lo >= WIDE or ri >= WIDE:
            continue
        for u in cands:
            inv[u].append((lo, ce, ri))
    us = [u for u in inv if len(inv[u]) > 1][:sample]
    if not us:
        print(f"  {voice}: every unit sits in exactly one exact context")
        return
    nk = np.array([len(inv[u]) for u in us])
    c_const = sum(1 for u in us if len({k[1] for k in inv[u]}) == 1)
    nl = np.array([len({k[0] for k in inv[u]}) for u in us])
    nr = np.array([len({k[2] for k in inv[u]}) for u in us])
    print(f"  {voice}: {len(us):,} sampled units in >1 exact context")
    print(f"    keys per unit   median {np.median(nk):.0f}  "
          f"p90 {np.percentile(nk, 90):.0f}  max {nk.max()}")
    print(f"    centre CONSTANT across those keys: "
          f"{100.0 * c_const / len(us):.1f}%")
    print(f"    distinct LEFT  contexts per unit  median {np.median(nl):.0f}")
    print(f"    distinct RIGHT contexts per unit  median {np.median(nr):.0f}")
    # Does one side stay pinned while the other varies?
    lpin = sum(1 for u in us if len({k[0] for k in inv[u]}) == 1)
    rpin = sum(1 for u in us if len({k[2] for k in inv[u]}) == 1)
    print(f"    LEFT pinned {100.0 * lpin / len(us):.1f}%, "
          f"RIGHT pinned {100.0 * rpin / len(us):.1f}%")

    def hp(x):
        return f"{names.get(x // 2, '?' + str(x // 2))}.{x % 2}"

    ex = sorted((u for u in us if 4 <= len(inv[u]) <= 9),
                key=lambda u: len(inv[u]))[:2]
    for u in ex:
        ks = sorted(inv[u])
        print(f"    e.g. uid {u} sits in {len(ks)} contexts:")
        print("         " + "   ".join(
            f"{hp(l)}|{hp(c)}|{hp(r)}" for l, c, r in ks))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--admission", default=None,
                    help="characterise which exact contexts admit one unit")
    ap.add_argument("--voices", default="jill,crsmara2")
    ap.add_argument("--worst", type=int, default=24)
    ap.add_argument("--thin", type=int, default=40,
                    help="units-per-context below which a class is 'thin'")
    a = ap.parse_args()

    voices = [s.strip() for s in a.voices.split(",") if s.strip()]
    if a.admission:
        print("ADMISSION RULE — which exact contexts contain one unit\n")
        for v in a.admission.split(","):
            nm = {i: n for n, i in
                  vb_build1.phone_index(V.Riff(V.read_encoded(
                      L.VOICES[v.strip()] / f"{v.strip()}.vin")).get(b"feat")
                  ).items()}
            admission(v.strip(), nm)
        return 0
    D = {v: scan(v) for v in voices}
    ref, tgt = voices[0], voices[-1]
    names = D[tgt][0]

    hps = sorted({h for v in voices for h in
                  set(D[v][1]) | set(D[v][2]) | set(D[v][3])})
    print(f"{len(hps)} half-phone classes seen across {', '.join(voices)}\n")

    rows = []
    for h in hps:
        nm = names.get(h // 2, f"?{h // 2}")
        side = h % 2
        cells = []
        tgt_units, tgt_med = 0, 0.0
        for v in voices:
            _n, ctx, units, wide, dl, _N, pool = D[v]
            c, u = ctx.get(h, 0), len(units.get(h, ()))
            p = pool.get(h, [])
            pmed = float(np.median(p)) if p else 0.0
            thin1 = float(np.mean(np.array(p) <= 2)) if p else 0.0
            cells.append(f"{c:>7,d}{u:>8,d}{pmed:>7.0f}{thin1:>7.0%}")
            if v == tgt:
                tgt_units, tgt_med = u, pmed
        rows.append((tgt_med, tgt_units, f"{nm}.{side}", "".join(cells)))

    hdr = f"{'hp':<8s}" + "".join(f"{v:>29s}" for v in voices)
    sub = f"{'':<8s}" + "".join(f"{'ctx':>7s}{'units':>8s}{'pool':>7s}"
                                f"{'<=2':>7s}" for _ in voices)
    missing = [r for r in rows if r[1] == 0]
    print("⛔ OUTRIGHT MISSING in " + tgt + " (no exact-context units at all):")
    if missing:
        print(hdr)
        print(sub)
        for _p, _u, nm, cells in missing:
            print(f"{nm:<8s}{cells}")
    else:
        print("   none — every half-phone class has exact-context units")

    print(f"\n⚠ THINNEST {a.worst} by MEDIAN POOL SIZE in {tgt}:")
    print(hdr)
    print(sub)
    for per, u, nm, cells in sorted(rows)[:a.worst]:
        print(f"{nm:<8s}{cells}")

    thin = [r for r in rows if r[0] <= a.thin]
    # ⭐ HOW MANY CONTEXTS DOES ONE UNIT SERVE? Our classes have FEWER
    # contexts than jill's AND shallower pools, which is only possible if her
    # units are indexed under many keys each and ours under about one. If so,
    # the shallow pools are a HARVEST property, not a corpus property, and no
    # amount of new audio addresses them.
    print(f"\n{'voice':<12s}{'exact ctx':>11s}{'postings':>11s}"
          f"{'distinct u':>12s}{'postings/unit':>15s}")
    for v in voices:
        _n, ctx, units, _w, _dl, N, pool = D[v]
        posts = sum(sum(p) for p in pool.values())
        uniq = len(set().union(*units.values())) if units else 0
        print(f"{v:<12s}{sum(ctx.values()):>11,d}{posts:>11,d}{uniq:>12,d}"
              f"{posts / max(uniq, 1):>15.1f}")

    print(f"\n{len(thin)} of {len(rows)} classes have a median pool of "
          f"{a.thin} or fewer in {tgt}; {len(missing)} missing.")
    print("ctx = exact-context prsl groups.  units = distinct uids reachable.")
    print("pool = MEDIAN candidates the DP sees in one context — the number "
          "that decides\n       whether it has a choice.  <=2 = share of "
          "contexts offering 2 or fewer.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
