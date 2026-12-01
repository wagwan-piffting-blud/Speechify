#!/usr/bin/env python3
"""Of the joins ACTUALLY PLAYED, how many are free, whitelisted, or penalties?

⚠ `SPFY_JOIN_DUMP` fires per DP edge CONSIDERED, so its branch histogram is
dominated by the candidate cross-product and describes the search, not the
audio. This classifies only the joins on the CHOSEN path -- one per adjacent
half-phone pair in the render -- which is the set a listener hears.

The engine's three outcomes, in `dag_join_cb` order:

    same_rec    curr == prev + 1 AND unit.flag_b        -> 0
    hash_hit    the `hash` whitelist has a cell         -> the stored cost
    miss        everything else                         -> MISSING_JOIN_COST

A miss is 1000 against target costs near 30, so a path full of misses is a
path the selector could not steer: every seam costs the same and only the
F0-edge curve breaks the tie. Raising the WHITELIST hit rate is therefore the
engine-faithful way to control where seams land -- it is pure voice data, it
needs no engine change, and real Speechify reads it.

Needs only the chosen path, so one render per text per voice.

    py vb_pathjoins.py --voices jill,tom,crsmara2 --n 12
"""
import argparse
import os
import re
import subprocess
import sys
from collections import Counter

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import SCRATCH, SYNTH_EXE   # noqa: E402
import vb_vin as V                     # noqa: E402
import vb_listen as L                  # noqa: E402
import vb_hashio as H                  # noqa: E402
from vb_joinpath import held_out       # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

MISSING_JOIN_COST = 1000.0
RE_HP = re.compile(r"^\s*hp\s+(\d+): uid=(\d+)\s*$")


class Voice:
    def __init__(self, name):
        d = L.VOICES[name]
        riff = V.Riff(V.read_encoded(d / f"{name}.vin"))
        ver, ud = V.unit_version(riff)
        stride = V.UNIT_LAYOUT[ver]["size"]
        self.n = len(ud) // stride
        raw = np.frombuffer(ud, dtype=np.uint8,
                            count=self.n * stride).reshape(self.n, stride)
        off = dict((f[0], f[1]) for f in V.UNIT_FIELDS[ver])
        self.flag_b = raw[:, off["flag_b"]].astype(np.uint8)
        blob = riff.get(b"hash")
        self.pairs = {}
        if blob:
            n_rows, n_cells, rows, cells = H.decode_hash(blob)
            lt, rt, ct = H.extract_pairs(n_rows, n_cells, rows, cells, self.n)
            cf = np.asarray(ct).view("<f4")
            self.pairs = dict(zip(zip(np.asarray(lt).tolist(),
                                      np.asarray(rt).tolist()),
                                  cf.tolist()))
        self.dir = d
        self.name = name

    def classify(self, prev, curr):
        """⚠ A HASH HIT IS NOT AUTOMATICALLY CHEAP. `vb_hashprice
        --blacklist-midphone` stores costs ABOVE MISSING_JOIN_COST on purpose,
        so counting every hit as cheap reported a blacklist arm at 94.5%
        "cheap" when a third of those hits cost 5000 -- five times a miss.
        Blacklisted hits are their own class."""
        if curr == prev + 1 and curr > 0 and curr < self.n \
                and self.flag_b[curr]:
            return "same_rec"
        c = self.pairs.get((prev, curr))
        if c is None:
            return "miss"
        return "blacklist" if c >= MISSING_JOIN_COST else "hash_hit"


def render_path(v, text, wav):
    cmd = [str(SYNTH_EXE), str(v.dir / f"{v.name}.vin"),
           str(v.dir / f"{v.name}8.vdb"), str(v.dir / f"{v.name}.vcf"),
           text, str(wav)]
    env = {k: x for k, x in os.environ.items() if not k.startswith("SPFY_")}
    env["SPFY_DUMP_PATH"] = "1"
    p = subprocess.run(cmd, capture_output=True, env=env, timeout=1800)
    out, uids = p.stdout.decode("utf-8", "replace"), {}
    for line in out.splitlines():
        m = RE_HP.match(line)
        if m:
            uids.setdefault(int(m.group(1)), int(m.group(2)))
    return [uids[k] for k in sorted(uids)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voices", default="jill,tom,crsmara2")
    ap.add_argument("--n", type=int, default=12)
    ap.add_argument("--texts", default=None)
    ap.add_argument("--out", default=str(SCRATCH / "vb_pathjoins"))
    a = ap.parse_args()

    if a.texts:
        texts = [l.strip() for l in open(a.texts, encoding="utf-8")
                 if l.strip()][:a.n]
    else:
        texts = held_out(a.n)
    os.makedirs(a.out, exist_ok=True)
    names = [s.strip() for s in a.voices.split(",") if s.strip()]
    print(f"{len(texts)} texts x {len(names)} voices, joins ON THE CHOSEN "
          f"PATH only\n")

    hdr = (f"  {'voice':<12s} {'joins':>8s} {'same_rec':>9s} "
           f"{'hash_hit':>9s} {'CHEAP':>8s} {"miss":>9s} {"BLACK":>7s}")
    print(hdr)
    print("  " + "-" * (len(hdr) - 2))
    for nm in names:
        v = Voice(nm)
        tal = Counter()
        for i, t in enumerate(texts):
            path = render_path(v, t, os.path.join(a.out, f"{nm}_{i}.wav"))
            for j in range(1, len(path)):
                p, c = path[j - 1], path[j]
                if p >= v.n or c >= v.n:
                    continue
                tal[v.classify(p, c)] += 1
        tot = sum(tal.values())
        if not tot:
            print(f"  {nm:<12s} (nothing)")
            continue
        sr = 100.0 * tal["same_rec"] / tot
        hh = 100.0 * tal["hash_hit"] / tot
        ms = 100.0 * tal["miss"] / tot
        bl = 100.0 * tal["blacklist"] / tot
        print(f"  {nm:<12s} {tot:>8,d} {sr:>8.1f}% {hh:>8.1f}% "
              f"{sr + hh:>7.1f}% {ms:>8.1f}% {bl:>7.1f}%   "
              f"({v.n:,} units, {len(v.pairs):,} pairs)")
    print("\n  CHEAP = same_rec + hash_hit, i.e. joins the engine did NOT")
    print("  charge MISSING_JOIN_COST for. Every `miss` costs the same 1000,")
    print("  so among misses only the F0-edge curve decides where a seam goes.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
