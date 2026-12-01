#!/usr/bin/env python3
"""The TARGET cost of what the DP actually picked, per slot, ours vs jill.

Everything measured in this investigation so far has been a property of a
TRANSITION -- pitch, level, spectrum, phase across a seam; miss rate; local
density. Every one of them was refuted by the ear, and the labels kept saying
the defect lives inside CONTIGUOUS audio, where by definition there is no
transition to blame.

The other half of the cost function was never looked at. The target cost says
how well a unit FITS ITS SLOT -- context, prosodic position, duration, energy.
A unit with a bad target cost is the wrong sound for that position, and it is
wrong for its whole duration rather than at its edges. That is the shape of
defect the labels describe.

`spfy_synth_trace --trace-stream` emits one `cand` record per candidate with
its target cost, one `slot` with the pool size, and one `pick` with the winner,
so the question is directly readable:

    absolute   how expensive is the winner
    regret     winner minus the cheapest thing in the same pool -- what the
               DP gave up on fit, presumably to buy a join
    rank       where the winner sat in its own pool

⭐ jill THROUGH THE SAME TRACER ON THE SAME TEXT. A target cost is in arbitrary
engine units; without her numbers "1.8" means nothing at all.

    py vb_tctrace.py --voice /home/wags/ctmp/crsmara_cov518 <texts...>
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

import vb_listen as L                       # noqa: E402
import vb_vin as V                          # noqa: E402
import vb_build1                            # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

TRACE = Path(r"/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth_trace")


def resolve(spec):
    d = L.VOICES.get(spec)
    if d is not None:
        return Path(d), spec
    p = Path(spec)
    v = sorted(p.glob("*.vin"))
    if len(v) != 1:
        raise SystemExit(f"{spec}: expected one .vin, found {len(v)}")
    return p, v[0].stem


def hp_names(spec):
    """half-phone class -> phone name, so `pau` can be excluded by NAME."""
    d, stem = resolve(spec)
    riff = V.Riff(V.read_encoded(d / f"{stem}.vin"))
    idx = vb_build1.phone_index(riff.get(b"feat"))
    f2n = {i: n for n, i in idx.items()}
    return {hp: f2n.get(hp // 2, "?") for hp in range(0, 200)}


def trace(spec, text):
    d, stem = resolve(spec)
    fd, wav = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    fd, src = tempfile.mkstemp(suffix=".txt")
    os.close(fd)
    Path(src).write_text(text, encoding="utf-8")
    r = subprocess.run([str(TRACE), "--trace-stream", str(d / f"{stem}.vin"),
                        str(d / f"{stem}8.vdb"), str(d / f"{stem}.vcf"),
                        "-f", src, wav],
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=1800)
    slots, cands, picks = {}, {}, {}
    for line in r.stdout.splitlines():
        if not line.startswith('{"stage"'):
            continue
        try:
            j = json.loads(line)
        except ValueError:
            continue
        st, dd = j["stage"], j["data"]
        if st == "slot":
            slots[dd["slot"]] = dd
        elif st == "cand":
            cands.setdefault(dd["slot"], []).append((dd["uid"], dd["tc"]))
        elif st == "pick":
            picks[dd["slot"]] = dd["uid"]
    return slots, cands, picks


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("texts", nargs="+")
    ap.add_argument("--voice", required=True)
    ap.add_argument("--ref", default="jill")
    ap.add_argument("--worst", type=int, default=12)
    ap.add_argument("--keep-pau", dest="skip_pau",
                    action="store_false", default=True)
    a = ap.parse_args()

    res = {}
    for spec in (a.ref, a.voice):
        chosen, regret, ranks, pools, rows = [], [], [], [], []
        nm = hp_names(spec)
        for t in a.texts:
            p = Path(t)
            slots, cands, picks = trace(
                spec, p.read_text(encoding="utf-8", errors="replace"))
            for s, uid in picks.items():
                pool = cands.get(s)
                if not pool:
                    continue
                # ⛔ EXCLUDE pau. 7 of the 12 worst-fitting slots were silence,
                # where a large target cost is not a defect anyone can hear,
                # and leaving them in inflated the headline by itself.
                ph = slots.get(s, {}).get("phone", -1)
                if a.skip_pau and nm.get(ph) == "pau":
                    continue
                tcs = np.array([c[1] for c in pool], float)
                mine = [c[1] for c in pool if c[0] == uid]
                if not mine:
                    continue          # winner came from an anchor slot
                mv = float(mine[0])
                lo = float(tcs.min())
                chosen.append(mv)
                regret.append(mv - lo)
                ranks.append(float((tcs < mv).mean()))
                pools.append(len(pool))
                rows.append((mv - lo, mv, lo, len(pool), s,
                             nm.get(ph, "?"), p.stem))
        res[spec] = (np.array(chosen), np.array(regret), np.array(ranks),
                     np.array(pools, float), rows)

    print(f"  {'arm':<22s} {'slots':>6s} {'pool':>6s} {'tc chosen':>10s} "
          f"{'p90':>7s} {'REGRET':>7s} {'p90':>7s} {'rank%':>6s} "
          f"{'regret>1':>9s}")
    for spec in (a.ref, a.voice):
        c, g, k, pl, _r = res[spec]
        if not c.size:
            continue
        print(f"  {os.path.basename(spec)[:22]:<22s} {c.size:>6d} "
              f"{pl.mean():>6.0f} {np.median(c):>10.3f} "
              f"{np.percentile(c, 90):>7.3f} {np.median(g):>7.3f} "
              f"{np.percentile(g, 90):>7.3f} {100.0*k.mean():>5.0f}% "
              f"{100.0*float((g > 1.0).mean()):>8.1f}%")

    rows = sorted(res[a.voice][4], reverse=True)[:a.worst]
    print(f"\n  the {len(rows)} slots where our winner gave up the most FIT:")
    print(f"  {'regret':>7s} {'tc':>7s} {'best':>7s} {'pool':>5s} "
          f"{'slot':>5s} {'phone':>5s}  text")
    for rg, mv, lo, n, s, ph, stem in rows:
        print(f"  {rg:>7.2f} {mv:>7.2f} {lo:>7.2f} {n:>5d} {s:>5d} "
              f"{ph:>5s}  {stem}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
