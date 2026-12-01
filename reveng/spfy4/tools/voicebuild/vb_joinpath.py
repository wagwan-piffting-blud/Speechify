#!/usr/bin/env python3
"""Which BRANCH does each join actually take at render time, per voice?

`vb_joinf0gate.py` reads the inventory and says whether the engine's F0-edge
gate CAN fire. This renders and says whether it DOES, which is the only version
of the claim that counts. `dag_join_cb` labels every edge it prices:

    same_rec       prev_uid + 1 == curr_uid and flag_b -- free, no F0 term
    hash_hit       the join whitelist had a cell for this pair
    miss_gate      hash miss AND (curr.c6c > 20 && prev.c80 < 15 && prev.c7c
                   > 20) -- MISSING_JOIN_COST + F0_EDGE_CHANGE_WEIGHT *
                   curve[step]. THIS is the pitch-continuity cost.
    miss_no_gate   hash miss, gate failed -- a flat MISSING_JOIN_COST with no
                   F0 term at all, so nothing distinguishes a smooth join from
                   a 6-semitone jump
    no_curve       the VIN carried no `hist` chunk

A voice whose f0 bytes are all zero scores 0% miss_gate by construction. The
number to watch is miss_gate as a share of all MISSES, since same_rec and
hash_hit were never eligible.

    python vb_joinpath.py --voices jill,donnaslim,donnaf0 --n 20
"""
import argparse
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import DATA, SCRATCH, SYNTH_EXE  # noqa: E402
import vb_listen as L  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

MISSING_JOIN_COST = 1000.0


def held_out(n):
    """The same lines vb_asrcheck scores, chosen the same way."""
    rows = json.loads(
        (DATA / "vb_corpus.json").read_text(encoding="utf-8"))["rows"]
    sel = set(json.loads(
        (DATA / "vb_selection.json").read_text(encoding="utf-8"))["ids"])
    held = [x for x in rows
            if x["source"] == "existing" and x["id"] not in sel
            and 6 <= len(x["text"].split()) <= 22]
    rnd = __import__("random").Random(4242)
    return [x["text"] for x in rnd.sample(held, min(n, len(held)))]


def render_joins(voice, text, out):
    """⚠ SPFY_JOIN_DUMP EMITS ONE LINE PER DP EDGE CONSIDERED, not per join on
    the chosen path. On a 280k-unit voice that is millions of lines per
    sentence: through subprocess PIPEs it deadlocks (a 20-line x 3-voice run
    hit the 600 s timeout with the wavs already written). Stream it to a file
    and keep the probe text SHORT."""
    d = L.VOICES[voice]
    cmd = [str(SYNTH_EXE), str(d / f"{voice}.vin"), str(d / f"{voice}8.vdb"),
           str(d / f"{voice}.vcf"), text, str(out)]
    env = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    # A PATH, not "1": spfy_dump_stream then gives a 1 MB fully-buffered file
    # instead of unbuffered stderr. "1" still works and is still one syscall
    # per edge, which is what made this unusable.
    errp = str(out) + ".err"
    env["SPFY_JOIN_DUMP"] = errp
    rows = []
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   env=env, timeout=1800)
    with open(errp, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if '"join":1' in line:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    pass
    os.remove(errp)
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voices", default="jill,donnaslim,donnaf0")
    ap.add_argument("--n", type=int, default=6)
    ap.add_argument("--texts", default=None,
                    help="probe THESE lines instead of the held-out corpus. "
                         "Keep them SHORT -- see render_joins.")
    ap.add_argument("--max-words", type=int, default=9,
                    help="cap held-out line length; the dump is per DP EDGE, "
                         "so cost grows with pool size x slots")
    ap.add_argument("--workers", type=int,
                    default=min(24, (os.cpu_count() or 8)))
    a = ap.parse_args()

    if a.texts:
        texts = [ln.strip() for ln in
                 open(a.texts, encoding="utf-8").read().splitlines()
                 if ln.strip() and not ln.startswith("#")][:a.n]
    else:
        texts = [t for t in held_out(200)
                 if len(t.split()) <= a.max_words][:a.n]
    outdir = SCRATCH / "vb_joinpath"
    os.makedirs(outdir, exist_ok=True)
    voices = [s.strip() for s in a.voices.split(",") if s.strip()]
    print(f"{len(texts)} lines x {len(voices)} voices\n")

    jobs = [(v, i, t) for v in voices for i, t in enumerate(texts)]

    def run(j):
        v, i, t = j
        return v, render_joins(v, t, outdir / f"{v}_{i:03d}.wav")

    out = {v: [] for v in voices}
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        for v, rows in ex.map(run, jobs):
            out[v].extend(rows)

    hdr = (f"{'voice':<12s}{'joins':>8s}{'same_rec':>10s}{'hash_hit':>10s}"
           f"{'miss_gate':>11s}{'miss_none':>11s}{'gate/miss':>11s}"
           f"{'curve med':>11s}{'curve p90':>11s}")
    print(hdr)
    print("-" * len(hdr))
    for v in voices:
        rows = out[v]
        if not rows:
            print(f"{v:<12s} no joins captured")
            continue
        p = [r.get("path", "") for r in rows]
        n = len(p)
        c = {k: p.count(k) for k in
             ("same_rec", "hash_hit", "hash_hit_w", "miss_gate",
              "miss_no_gate", "no_curve")}
        hit = c["hash_hit"] + c["hash_hit_w"]
        miss = c["miss_gate"] + c["miss_no_gate"] + c["no_curve"]
        cv = np.array([r["cost"] - MISSING_JOIN_COST for r in rows
                       if r.get("path") == "miss_gate"])
        med = f"{np.median(cv):.3f}" if cv.size else "-"
        p90 = f"{np.percentile(cv, 90):.3f}" if cv.size else "-"
        print(f"{v:<12s}{n:>8,d}{c['same_rec'] / n:>9.1%}{hit / n:>10.1%}"
              f"{c['miss_gate'] / n:>11.1%}{c['miss_no_gate'] / n:>11.1%}"
              f"{(c['miss_gate'] / miss if miss else 0):>11.1%}"
              f"{med:>11s}{p90:>11s}")
    print("\ncurve = the F0-edge contribution actually charged "
          "(cost - MISSING_JOIN_COST)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
