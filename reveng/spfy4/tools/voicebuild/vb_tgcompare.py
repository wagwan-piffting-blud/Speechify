#!/usr/bin/env python3
"""Two alignment arms, compared per phone, against a voice with TRUE boundaries.

⭐ THIS EXISTS BECAUSE LIKELIHOOD LIED. Choosing between an 8 kHz and a 16 kHz
alignment of Donna's corpus, MFA's own `speech_log_likelihood` preferred 8 kHz
on 294 of 300 paired utterances (p 1e-78) and its `phone_duration_deviation`
called it a tie. Both were wrong: at 8 kHz the aligner was cutting /s/ at
**30 ms** where 16 kHz cut it at **110 ms**, because /s/ carries nearly all its
energy above the 4 kHz Nyquist of the 8 kHz arm.

The reason likelihood cannot see this is worth keeping: frames assigned to a
CLIPPED /s/ are excellent /s/ frames, so the model scores them highly. It never
sees the frames it handed to the neighbours. A likelihood is a statement about
the frames you kept.

What DOES see it is a phone whose boundaries are known. Vendor jill and tom
carry their own unit table, so their half-phone durations are truth, and any
arm whose /s/ lands nowhere near theirs is wrong regardless of its likelihood.

Read three things, in this order:

    1. do the two arms differ per phone, and by how much
    2. is the difference CONFINED to a class (fricatives) or across the board
       -- across the board is a definition shift, not a discovery
    3. which arm lands nearer a vendor's own durations

    python vb_tgcompare.py --a /home/wags/ctmp/donna_tg8/donna --b /home/wags/ctmp/donna_tg/donna
    python vb_tgcompare.py --a <dir> --b <dir> --ref jill --label-a 8kHz --label-b 16kHz
"""
import argparse
import os
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from vb_build1 import phone_tier, SILENCE  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

# Grouped by where the energy is, which is the axis a sample-rate change acts
# on. /s/ /z/ are almost entirely above 4 kHz; /v/ /hh/ almost entirely below.
FRIC = ("S", "Z", "SH", "ZH", "F", "V", "TH", "DH", "CH", "JH", "HH")
VOW = ("AA", "AE", "AH", "AO", "AW", "AY", "EH", "ER", "EY",
       "IH", "IY", "OW", "OY", "UH", "UW")
OTHER = ("P", "T", "K", "B", "D", "G", "M", "N", "NG", "L", "R", "W", "Y")

# The ARPAbet the aligner emits, collapsed to the engine's phone names, so a
# vendor's own unit table can be compared with an aligner's output.
TO_ENGINE = {"AA": "aa", "AE": "ae", "AH": "ah", "AO": "ao", "AW": "aw",
             "AY": "ay", "EH": "eh", "ER": "er", "EY": "ey", "IH": "ih",
             "IY": "iy", "OW": "ow", "OY": "oy", "UH": "uh", "UW": "uw",
             "B": "b", "CH": "ch", "D": "d", "DH": "dh", "F": "f", "G": "g",
             "HH": "hh", "JH": "jh", "K": "k", "L": "l", "M": "m", "N": "n",
             "NG": "ng", "P": "p", "R": "r", "S": "s", "SH": "sh", "T": "t",
             "TH": "th", "V": "v", "W": "w", "Y": "y", "Z": "z", "ZH": "zh"}


def durs(d, stem):
    out = defaultdict(list)
    for s, e, lab in phone_tier(d / f"{stem}.TextGrid"):
        lab = lab.strip()
        if lab.lower() in SILENCE:
            continue
        base = "".join(c for c in lab.upper() if not c.isdigit())
        out[base].append(1000.0 * (e - s))
    return out


def vendor_half_ms(voice):
    """Median HALF-phone duration per phone from a vendor's own unit table.

    Read the same way `vb_phoneinv` reads it -- `phone_center` indexes the
    labl->feat mapping, not feat directly, and `dur_like` is a u16 at +0x0A.
    """
    import vb_vin as V
    import vb_listen as L
    import vb_prsl as P
    import vb_build1

    d = L.VOICES[voice]
    riff = V.Riff(V.read_encoded(d / f"{voice}.vin"))
    idx = vb_build1.phone_index(riff.get(b"feat"))
    f2n = {i: nm for nm, i in idx.items()}
    l2f = P.labl_to_feat(riff)
    names = ({l: f2n.get(f, f"?{f}") for l, f in l2f.items()} if l2f else f2n)
    ver, ud = V.unit_version(riff)
    stride = V.UNIT_LAYOUT[ver]["size"]
    n = len(ud) // stride
    raw = np.frombuffer(ud, dtype=np.uint8, count=n * stride).reshape(n, stride)
    off = dict((f[0], f[1]) for f in V.UNIT_FIELDS[ver])
    pc = raw[:, off["phone_center"]].astype(np.int32)
    dur = (raw[:, off["dur_like"]].astype(np.int64)
           | (raw[:, off["dur_like"] + 1].astype(np.int64) << 8))
    per = defaultdict(list)
    for u in range(n):
        nm = names.get(int(pc[u]))
        if nm:
            per[nm].append(int(dur[u]))
    return {k: float(np.median(v)) for k, v in per.items() if len(v) >= 30}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--a", required=True, help="first TextGrid directory")
    ap.add_argument("--b", required=True, help="second TextGrid directory")
    ap.add_argument("--label-a", default="A")
    ap.add_argument("--label-b", default="B")
    ap.add_argument("--ref", default=None,
                    help="vendor voice whose unit table is TRUTH (jill, tom)")
    ap.add_argument("--min-n", type=int, default=50)
    a = ap.parse_args()

    A, B = Path(a.a), Path(a.b)
    stems = sorted({p.stem for p in A.glob("*.TextGrid")} &
                   {p.stem for p in B.glob("*.TextGrid")})
    if not stems:
        print("no stems aligned in BOTH directories", file=sys.stderr)
        return 1
    print(f"{a.label_a}: {len(list(A.glob('*.TextGrid'))):,} TextGrids\n"
          f"{a.label_b}: {len(list(B.glob('*.TextGrid'))):,} TextGrids\n"
          f"paired on {len(stems):,} aligned in BOTH\n")

    da, db = defaultdict(list), defaultdict(list)
    for s in stems:
        for k, v in durs(A, s).items():
            da[k].extend(v)
        for k, v in durs(B, s).items():
            db[k].extend(v)

    ref = vendor_half_ms(a.ref) if a.ref else {}
    if a.ref and not ref:
        print(f"  ⚠ could not read {a.ref}'s unit table; no truth column\n")

    rows = []
    for k in sorted(set(da) | set(db)):
        x, y = da.get(k, []), db.get(k, [])
        if len(x) < a.min_n or len(y) < a.min_n:
            continue
        rows.append((k, len(x), float(np.median(x)), float(np.median(y))))

    def block(title, keys):
        sel = [r for r in rows if r[0] in keys]
        if not sel:
            return None
        print(f"  {title}")
        hdr = (f"    {'phone':<6s} {'n':>7s} {a.label_a:>9s} {a.label_b:>9s} "
               f"{'ratio':>7s}")
        if ref:
            hdr += f" {'vendor':>8s} {'nearer':>7s}"
        print(hdr)
        for k, n, ma, mb in sorted(sel, key=lambda r: -(r[3] / max(r[2], .1))):
            line = (f"    {k:<6s} {n:7,d} {ma:9.1f} {mb:9.1f} "
                    f"{mb/max(ma,.1):7.3f}")
            if ref:
                # The vendor table stores HALF-phones; an aligner interval is a
                # whole phone, so the truth to compare against is 2x.
                t = ref.get(TO_ENGINE.get(k, k.lower()))
                if t:
                    full = 2.0 * t
                    near = a.label_a if abs(ma - full) <= abs(mb - full) \
                        else a.label_b
                    line += f" {full:8.1f} {near:>7s}"
            print(line)
        r = [x[3] / max(x[2], .1) for x in sel]
        med = float(np.median(r))
        print(f"    median ratio {med:.3f}\n")
        return med

    mf = block("FRICATIVES AND AFFRICATES  (energy above 4 kHz)", FRIC)
    mv = block("VOWELS  (the control -- a rate change must NOT move these)",
               VOW)
    block("STOPS, NASALS, APPROXIMANTS", OTHER)

    if mf is not None and mv is not None:
        print(f"  fricative median ratio {mf:.3f}   vowel median ratio "
              f"{mv:.3f}")
        if mf > mv + 0.05:
            print(f"  -> {a.label_b} lengthens FRICATIVES specifically. "
                  f"{a.label_a} is clipping them.")
        elif abs(mf - mv) <= 0.05:
            print("  -> both classes move together: a definition shift, not a "
                  "finding about fricatives.")
        else:
            print(f"  -> {a.label_b} does not lengthen fricatives relative to "
                  f"vowels.")
    if ref:
        wins = {a.label_a: 0, a.label_b: 0}
        for k, _n, ma, mb in rows:
            t = ref.get(TO_ENGINE.get(k, k.lower()))
            if not t:
                continue
            full = 2.0 * t
            wins[a.label_a if abs(ma - full) <= abs(mb - full)
                 else a.label_b] += 1
        print(f"\n  nearer {a.ref}'s own boundaries, per phone: "
              + ", ".join(f"{k} {v}" for k, v in wins.items()))
        print("  ⚠ a vendor is a DIFFERENT SPEAKER -- read this as a sanity "
              "range, not a target.\n     A 3x gap on one phone class is a "
              "finding; 10-20% on a few is not.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
