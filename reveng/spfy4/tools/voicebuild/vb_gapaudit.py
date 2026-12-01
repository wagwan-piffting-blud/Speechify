#!/usr/bin/env python3
"""Every phone x POSITION, ours against the vendor, on identical text.

The `el` hole was invisible to a per-phone number: pooled, `el` looked merely
thin, but split by position it is 14 mid-sentence and 2 phrase-final. Any
audit that does not split by position will keep hiding that shape, and it is
the shape that produces "internation-".

For each half-phone slot of each render this records

    phone          from the FE's own syllable keys, not from the text
    position       final   = the last slot before a phrase-final pause
                   pre-pau = any other slot followed by a pause
                   medial  = everything else
    pool           the preselection pool the DP was offered (ours)
    duration       realised ms, read from the chosen path against the unit
                   table -- the engine plays segmentation verbatim

and reports per (phone, position): our median pool, and our realised duration
against the reference voice's on the SAME text through the SAME engine.

⚠ POOL AND DURATION ARE DIFFERENT FAILURES. A deep pool of uniformly short
units still cannot produce a long phone (engine fact 1: nothing lengthens a
unit). A shallow pool with good units is a selection problem. Rank on both.

⚠ THE REFERENCE IS A CEILING, NOT A TARGET TO MATCH EVERYWHERE. jill is a
different speaker; a ratio near 1.0 means "we have material of the right
extent", not "we sound like her".

    py vb_gapaudit.py --n 40 --worst 25
"""
import argparse
import os
import re
import statistics
import subprocess
import sys
from collections import defaultdict

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import SCRATCH, SYNTH_EXE   # noqa: E402
import vb_vin as V                     # noqa: E402
import vb_listen as L                  # noqa: E402
from vb_joinpath import held_out       # noqa: E402
from vb_slotcands import hp_phones, RE_SLOT, RE_HP   # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def durations(voice):
    d = L.VOICES[voice]
    riff = V.Riff(V.read_encoded(d / f"{voice}.vin"))
    ver, ud = V.unit_version(riff)
    stride = V.UNIT_LAYOUT[ver]["size"]
    n = len(ud) // stride
    raw = np.frombuffer(ud, dtype=np.uint8, count=n * stride).reshape(n, stride)
    off = dict((f[0], f[1]) for f in V.UNIT_FIELDS[ver])
    return (raw[:, off["dur_like"]].astype(np.int64)
            | (raw[:, off["dur_like"] + 1].astype(np.int64) << 8))


def render(voice, text, wav, sink):
    d = L.VOICES[voice]
    cmd = [str(SYNTH_EXE), str(d / f"{voice}.vin"), str(d / f"{voice}8.vdb"),
           str(d / f"{voice}.vcf"), text, str(wav)]
    env = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    # ⭐ POINT THE CANDIDATE DUMP AT A FILE ON PURPOSE. The per-candidate
    # lines go to the dump stream while the `hp_comp_slot` HEADER goes to
    # stderr, so a file sink gives pool_n on stderr at a fraction of the cost
    # of streaming every candidate through an unbuffered pipe.
    env["SPFY_HP_COMP_DUMP"] = str(sink)
    env["SPFY_DUMP_PATH"] = "1"
    env["SPFY_PSA_DEBUG"] = "1"
    p = subprocess.run(cmd, capture_output=True, env=env, timeout=1800)
    return (p.stdout.decode("utf-8", "replace"),
            p.stderr.decode("utf-8", "replace"))


def positions(ph, n_hp):
    """hp -> position label.

    ⚠⚠ DO NOT KEY THIS OFF `pau` SLOTS. `hp_phones` reads the FE's PSA[SYL]
    keys, and `spfy_synth.c` ABORTS a syllable key the moment it contains
    "pau" -- so a pause never appears in `ph` at all. A pause-based detector
    therefore labels every slot "medial", silently, and the audit then reports
    carrier phones under the phrase-final heading. It did exactly that once.

    The last phone slot present IS the phrase-final one, so use that directly.
    """
    if not ph:
        return {}
    last = max(ph)
    pos = {}
    for h in ph:
        # A phone occupies (h, h+1); the final group is the one holding `last`.
        pos[h] = "final" if h >= last - 1 else "medial"
    return pos


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", default="crsmara2")
    ap.add_argument("--ref", default="jill")
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--texts", default=None)
    ap.add_argument("--worst", type=int, default=25)
    ap.add_argument("--min-n", type=int, default=6)
    ap.add_argument("--out", default=str(SCRATCH / "vb_gapaudit"))
    a = ap.parse_args()

    texts = ([l.strip() for l in open(a.texts, encoding="utf-8") if l.strip()]
             [:a.n] if a.texts else held_out(a.n))
    os.makedirs(a.out, exist_ok=True)
    sink = os.path.join(a.out, "_cands.txt")
    dur = {v: durations(v) for v in (a.voice, a.ref)}
    pool = defaultdict(list)
    ms = {a.voice: defaultdict(list), a.ref: defaultdict(list)}
    print(f"{len(texts)} texts   arm {a.voice}   ceiling {a.ref}\n")

    for i, t in enumerate(texts):
        for v in (a.voice, a.ref):
            sout, serr = render(v, t, os.path.join(a.out, f"{v}.wav"), sink)
            ph = hp_phones(serr)
            if not ph:
                continue
            uids = {}
            for line in sout.splitlines():
                m = RE_HP.match(line)
                if m:
                    uids.setdefault(int(m.group(1)), int(m.group(2)))
            pos = positions(ph, max(ph) + 1)
            pools = {int(m.group(1)): int(m.group(3))
                     for m in RE_SLOT.finditer(serr)}
            # A phone is two consecutive half-phones; score it as a whole.
            for h in sorted(ph):
                nm = ph[h]
                if not nm.endswith(".0") or nm.startswith("pau."):
                    continue
                base, p = nm[:-2], pos.get(h, "medial")
                u0, u1 = uids.get(h), uids.get(h + 1)
                if u0 is None or u1 is None:
                    continue
                if u0 >= len(dur[v]) or u1 >= len(dur[v]):
                    continue
                ms[v][(base, p)].append(int(dur[v][u0]) + int(dur[v][u1]))
                if v == a.voice and h in pools:
                    pool[(base, p)].append(pools[h])
        if (i + 1) % 10 == 0:
            print(f"  {i + 1}/{len(texts)} texts", flush=True)

    rows = []
    for k, ours in ms[a.voice].items():
        theirs = ms[a.ref].get(k, [])
        if len(ours) < a.min_n or len(theirs) < a.min_n:
            continue
        mo, mt = statistics.median(ours), statistics.median(theirs)
        pl = statistics.median(pool.get(k, [0])) if pool.get(k) else 0
        rows.append((mo / mt if mt else float("nan"), k, len(ours), pl, mo, mt))
    rows.sort()

    print(f"\n{len(rows)} (phone, position) cells with n >= {a.min_n} in both")
    hdr = (f"  {'phone':<6s} {'position':<9s} {'n':>5s} {'pool':>6s} "
           f"{'ours':>7s} {a.ref:>7s} {'ratio':>7s}")
    print("\nWORST BY DURATION RATIO (we cannot lengthen a unit -- these need "
          "material):")
    print(hdr)
    print("  " + "-" * (len(hdr) - 2))
    for r, k, n, pl, mo, mt in rows[:a.worst]:
        flag = "   ⛔" if r < 0.70 else ("   ⚠" if r < 0.85 else "")
        print(f"  {k[0]:<6s} {k[1]:<9s} {n:>5d} {pl:>6.0f} {mo:>7.0f} "
              f"{mt:>7.0f} {r:>7.2f}{flag}")

    thin = sorted((statistics.median(v), k, len(v))
                  for k, v in pool.items() if len(v) >= a.min_n)
    print("\nSHALLOWEST POOLS (selection had little to choose from):")
    print(f"  {'phone':<6s} {'position':<9s} {'n':>5s} {'pool':>6s}")
    print("  " + "-" * 30)
    for p, k, n in thin[:a.worst]:
        flag = "   ⛔" if p <= 5 else ("   ⚠" if p <= 20 else "")
        print(f"  {k[0]:<6s} {k[1]:<9s} {n:>5d} {p:>6.0f}{flag}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
