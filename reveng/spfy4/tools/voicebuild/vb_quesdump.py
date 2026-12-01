#!/usr/bin/env python3
"""Dump a `durt` / `f0tr` question inventory with label names attached.

vb_wagon.h's claim is that the questions are a LANGUAGE asset -- hand-authored
phonetic classes shared 152/154 between tom and jill -- rather than speaker
data. If that holds, the inventory can be authored from the phone set instead
of inherited from a donor, which is what the ownership mandate needs. Print it
so the classes can be read and named.

    py vb_quesdump.py --voices jill,tom --chunk durt
"""
import argparse
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

import vb_vin as V      # noqa: E402
import vb_listen as L   # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

# The engine's own CART walker, FUN_08e87c90 (spfy_synth.c:1156).
KEYNAME = {1: "sylType", 2: "sylInPhrase", 3: "LEFTlabel", 4: "RIGHTlabel",
           5: "hpInSyl", 7: "wordInPhrase", 8: "sylInWord", 9: "phoneInSyl"}


def subchunks(body):
    p = 0
    while p + 8 <= len(body):
        cid = body[p:p + 4]
        sz = struct.unpack_from("<I", body, p + 4)[0]
        yield cid, body[p + 8:p + 8 + sz]
        p += 8 + sz + (sz & 1)


def parse_labl(d):
    """u32 count, then u16-length-prefixed names -- NOT NUL-terminated.

    ⚠ Reading them as C strings shifts every name by one and silently
    renumbers the LEFTlabel/RIGHTlabel question sets, which is exactly the
    kind of off-by-one that reads as "the vendors disagree".
    """
    n = struct.unpack_from("<I", d, 0)[0]
    out, q = [], 4
    while q + 2 <= len(d) and len(out) < n:
        ln = struct.unpack_from("<H", d, q)[0]
        out.append(d[q + 2:q + 2 + ln].decode("latin1"))
        q += 2 + ln
    return out


def ques(path, chunk):
    """-> (labels, [(key, [values])]) both taken from the tree chunk itself."""
    riff = V.Riff(V.read_encoded(path))
    body = riff.get(chunk.encode())
    qd = None
    lab = []
    for cid, d in subchunks(body):
        if cid == b"ques":
            qd = d
        elif cid == b"labl":
            lab = parse_labl(d)
        elif cid == b"trhd":
            for c2, d2 in subchunks(d):
                if c2 == b"ques":
                    qd = d2
                elif c2 == b"labl":
                    lab = parse_labl(d2)
    if qd is None:
        raise SystemExit(f"{path}: {chunk} has no ques")
    cnt = struct.unpack_from("<I", qd, 0)[0]
    out, off = [], 4
    for _ in range(cnt):
        key = qd[off]
        nv = struct.unpack_from("<I", qd, off + 1)[0]
        off += 5
        vals = list(struct.unpack_from(f"<{nv}I", qd, off))
        off += nv * 4
        out.append((key, vals))
    return lab, out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voices", default="jill,tom")
    ap.add_argument("--chunk", default="durt")
    ap.add_argument("--max", type=int, default=200)
    a = ap.parse_args()

    sets = {}
    for voice in a.voices.split(","):
        voice = voice.strip()
        p = str(L.VOICES[voice] / f"{voice}.vin")
        lab, qs = ques(p, a.chunk)
        sets[voice] = (lab, qs)
        print(f"=== {voice}  {a.chunk}  {len(qs)} questions, "
              f"{len(lab)} labels ===")
        for i, (key, vals) in enumerate(qs[:a.max]):
            kn = KEYNAME.get(key, f"key{key}")
            if key in (3, 4) and lab:
                shown = " ".join(lab[v] if v < len(lab) else str(v)
                                 for v in vals)
            else:
                shown = " ".join(str(v) for v in vals)
            print(f"  q{i:3d} {kn:<12s} n={len(vals):2d}  {shown}")
        print()

    # Do the two vendors agree once labels are resolved to NAMES?
    names = list(sets)
    if len(names) == 2:
        (la, qa), (lb, qb) = sets[names[0]], sets[names[1]]

        def norm(lab, q):
            key, vals = q
            if key in (3, 4) and lab:
                return (key, tuple(sorted(lab[v] if v < len(lab) else str(v)
                                          for v in vals)))
            return (key, tuple(sorted(vals)))

        sa = [norm(la, q) for q in qa]
        sb = [norm(lb, q) for q in qb]
        inter = len(set(sa) & set(sb))
        print(f"  {names[0]} vs {names[1]}: {inter} of {len(set(sa))} / "
              f"{len(set(sb))} question SETS identical once resolved to "
              f"phone names")
        only_a = [q for q in set(sa) - set(sb)]
        only_b = [q for q in set(sb) - set(sa)]
        for tag, only in ((names[0], only_a), (names[1], only_b)):
            for key, vals in only[:6]:
                print(f"    only in {tag}: {KEYNAME.get(key, key)} "
                      f"{' '.join(map(str, vals))}")


if __name__ == "__main__":
    main()
