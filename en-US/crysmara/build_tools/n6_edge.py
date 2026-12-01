"""Pitch jump ACROSS word boundaries of n6_score.py runs vs Donna: F0 median over the last 40 ms of a word against
the first 40 ms of the next (both voiced), on clips and word pairs every run scored.
  python n6_edge.py SCORE_DIR [SCORE_DIR ...]"""
import json
import math
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parent))
from n6_agree import DONNA  # noqa: E402
from n6_score import f0_track  # noqa: E402

W = 0.04


def edge(track, a, b):
    t, f = track
    v = f[(t >= a) & (t < b) & (f > 0)]
    return float(np.median(v)) if len(v) >= 2 else None


def track_of(path):
    x, sr = sf.read(str(path))
    if x.ndim > 1:
        x = x.mean(axis=1)
    return f0_track(x, sr)


def jumps(run_dir, stem, ws, donna):
    tr = track_of(run_dir / "wav" / f"{stem}.wav")
    out = {}
    for fe, r in ws.items():
        q = ws.get(fe + 1)
        if not q:
            continue
        a = edge(tr, r["r"][1] - W, r["r"][1])
        b = edge(tr, q["r"][0], q["r"][0] + W)
        da = edge(donna, r["d"][1] - W, r["d"][1])
        db = edge(donna, q["d"][0], q["d"][0] + W)
        if a and b and da and db and q["d"][0] - r["d"][1] < 0.05:
            out[fe] = (abs(12 * math.log2(b / a)), abs(12 * math.log2(db / da)))
    return out


def main():
    dirs = [Path(p) for p in sys.argv[1:]]
    runs = {d: json.loads((d / "score.json").read_text()) for d in dirs}
    common = sorted(set.intersection(*({r["stem"] for r in rs} for rs in runs.values())))
    donna = {}
    with ThreadPoolExecutor(22) as ex:
        for s, t in zip(common, ex.map(lambda s: track_of(DONNA / f"{s}.wav"), common)):
            donna[s] = t
    res = {}
    for d, rs in runs.items():
        by = defaultdict(dict)
        for r in rs:
            if r["stem"] in donna:
                by[r["stem"]][r["fe"]] = r
        with ThreadPoolExecutor(22) as ex:
            res[d] = dict(zip(common, ex.map(lambda s: jumps(d, s, by[s], donna[s]), common)))
    keys = set.intersection(*({(s, fe) for s, js in r.items() for fe in js} for r in res.values()))
    print(f"{len(common)} clips, {len(keys)} contiguous word pairs (no pause in Donna) voiced in every run")
    for d, r in res.items():
        v = np.array([r[s][fe][0] for s, fe in keys])
        dn = np.array([r[s][fe][1] for s, fe in keys])
        print(f"{d.name:34s} edge jump median {np.median(v):.2f} st (Donna {np.median(dn):.2f}); "
              f"p90 {np.quantile(v, .9):.2f} (Donna {np.quantile(dn, .9):.2f}); "
              f">3 st {np.mean(v > 3):.1%} (Donna {np.mean(dn > 3):.1%})")


if __name__ == "__main__":
    main()
