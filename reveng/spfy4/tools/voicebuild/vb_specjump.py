#!/usr/bin/env python3
"""Spectral LURCHES: the tail, not the median, and split by text domain.

*"It TaLkS lIkE tHiS sometimes, but other times it IS good and smooth."*

That is why every statistic so far has looked fine. sd, jitter, step50, join
miss rate and spectral ratio are all MEDIANS or means over a whole utterance,
and a defect that fires on one join in thirty cannot move any of them. An
intermittent fault lives in the TAIL.

And it should depend on the TEXT. On weather bulletins the DP finds long native
runs (77-79% of played joins are same_rec) and sounds good; on text the corpus
never carried it has to splice, and that is where it breaks. So this reports
in-domain and out-of-domain separately.

⭐ THE CONTROL IS BUILT IN AND IT CAN FAIL. Consecutive frames INSIDE a unit
are continuous audio, so their spectral change is the floor -- what "no join"
looks like through this exact instrument. If the p99 is not far above that
floor, the instrument is not seeing splices at all and no comparison from it
means anything. Read the floor before the comparison.

Frames are 20 ms / 5 ms hop, 20 log bands, MEAN REMOVED per frame so a gain
difference does not read as a spectral one (the same normalisation
vb_hash_cost.c uses for join costs).

    py vb_specjump.py --voices jill,crsmara2s --n 24
"""
import argparse
import os
import statistics
import subprocess
import sys
import wave

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import DATA, SCRATCH, SYNTH_EXE   # noqa: E402
import vb_listen as L                        # noqa: E402
from vb_joinpath import held_out             # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

SR = 8000
WIN = 160       # 20 ms
HOP = 40        # 5 ms
NB = 20


def read8k(path):
    with wave.open(path) as w:
        sr, nch, sw = w.getframerate(), w.getnchannels(), w.getsampwidth()
        if sw != 2:
            return None
        x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")
    if nch > 1:
        x = x[::nch]
    x = x.astype(np.float64) / 32768.0
    if sr != SR:
        n = int(round(len(x) * SR / sr))
        if n < 2:
            return None
        x = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x)
    return x


def bands(x):
    """log band energies per frame, mean removed."""
    n = 1 + (len(x) - WIN) // HOP
    if n < 3:
        return None
    w = np.hanning(WIN)
    edges = np.linspace(0, WIN // 2, NB + 1).astype(int)
    out = np.zeros((n, NB))
    for i in range(n):
        seg = x[i * HOP:i * HOP + WIN] * w
        sp = np.abs(np.fft.rfft(seg)) ** 2
        for b in range(NB):
            a0, a1 = edges[b], max(edges[b + 1], edges[b] + 1)
            out[i, b] = np.log(sp[a0:a1].sum() + 1e-12)
    # frames that are essentially silence carry no spectrum worth comparing
    keep = out.sum(axis=1) > np.percentile(out.sum(axis=1), 15)
    out = out - out.mean(axis=1, keepdims=True)
    return out, keep


def render(voice, text, wav):
    d = L.VOICES[voice]
    if os.path.isfile(wav):
        return True
    cmd = [str(SYNTH_EXE), str(d / f"{voice}.vin"), str(d / f"{voice}8.vdb"),
           str(d / f"{voice}.vcf"), text, str(wav)]
    env = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    subprocess.run(cmd, capture_output=True, env=env, timeout=900)
    return os.path.isfile(wav)


def measure(voice, texts, tag, out):
    d = []
    for i, t in enumerate(texts):
        wav = os.path.join(out, f"{voice}_{tag}_{i}.wav")
        if not render(voice, t, wav):
            continue
        x = read8k(wav)
        if x is None or len(x) < SR // 4:
            continue
        r = bands(x)
        if r is None:
            continue
        b, keep = r
        for k in range(1, len(b)):
            if keep[k] and keep[k - 1]:
                d.append(float(np.linalg.norm(b[k] - b[k - 1])))
    return sorted(d)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voices", default="jill,crsmara2s")
    ap.add_argument("--n", type=int, default=24)
    ap.add_argument("--out", default=str(SCRATCH / "vb_specjump"))
    a = ap.parse_args()

    os.makedirs(a.out, exist_ok=True)
    indom = held_out(a.n)
    p = DATA / "vb_final_probe.txt"
    outdom = ([l.strip() for l in open(p, encoding="utf-8") if l.strip()]
              [:a.n] if p.is_file() else [])
    sets = [("weather (in-domain)", indom, "wx")]
    if outdom:
        sets.append(("general (OUT of domain)", outdom, "gen"))

    for label, texts, tag in sets:
        print(f"\n{label}: {len(texts)} texts")
        print(f"  {'voice':<12s} {'frames':>9s} {'median':>8s} {'p95':>8s} "
              f"{'p99':>8s} {'p99/med':>8s}")
        print("  " + "-" * 58)
        base = None
        for v in [s.strip() for s in a.voices.split(",") if s.strip()]:
            d = measure(v, texts, tag, a.out)
            if len(d) < 100:
                print(f"  {v:<12s} (no measurement)")
                continue
            med = statistics.median(d)
            p95 = d[int(0.95 * len(d))]
            p99 = d[int(0.99 * len(d))]
            row = (med, p95, p99, p99 / med)
            if base is None:
                base = row
            print(f"  {v:<12s} {len(d):>9,d} {med:>8.3f} {p95:>8.3f} "
                  f"{p99:>8.3f} {row[3]:>8.2f}")
        print("  median IS the floor -- consecutive frames inside one unit. "
              "If p99/med is\n  near 1 the instrument cannot see splices and "
              "nothing here is readable.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
