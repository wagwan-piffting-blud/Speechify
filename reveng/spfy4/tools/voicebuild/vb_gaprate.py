#!/usr/bin/env python3
"""Count the dropouts per second in rendered speech. The stutter, as a number.

The complaint is audible ("stuttery") and the waveform showed why: 53
low-energy gaps in 15.4 seconds, several with near-vertical edges. That is
measurable, and vendor Jill rendering the SAME text is the control -- some gaps
are real pauses and a voice with none would be wrong too, so what matters is
the excess over hers.

    python vb_gaprate.py --n 24 --voices jill,donnart
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import wave
from concurrent.futures import ThreadPoolExecutor

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import BUILD, DATA  # noqa: E402
import vb_listen as L  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

SYNTH = BUILD / "src" / "cli" / "spfy_synth.exe"


def gaps(path, min_ms=8.0, frac=0.03):
    """(n_gaps, seconds, [durations_ms], [edge_ms]) for one render."""
    with wave.open(str(path)) as w:
        sr = w.getframerate()
        x = np.frombuffer(w.readframes(w.getnframes()),
                          dtype="<i2").astype(np.float64) / 32768.0
    if x.size < sr // 4:
        return None
    win = int(sr * 0.005)
    env = np.sqrt(np.convolve(x * x, np.ones(win) / win, mode="same"))
    q = float(np.percentile(env, 95))
    if q <= 0:
        return None
    low = env < frac * q
    out, edges, i = [], [], 0
    while i < len(low):
        if low[i]:
            j = i
            while j < len(low) and low[j]:
                j += 1
            ms = 1000.0 * (j - i) / sr
            if ms >= min_ms:
                out.append(ms)
                hi = 0.5 * q
                k = i
                while k > 0 and env[k] < hi and i - k < sr // 10:
                    k -= 1
                edges.append(1000.0 * (i - k) / sr)
            i = j
        else:
            i += 1
    # Trim leading/trailing silence from the duration: a render's own lead-in
    # is not a dropout and counting it would flatter a slow voice.
    nz = np.flatnonzero(~low)
    span = (nz[-1] - nz[0]) / sr if nz.size > 1 else x.size / sr
    return len(out), span, out, edges


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=24)
    ap.add_argument("--voices", default="jill,donnart")
    ap.add_argument("--workers", type=int, default=min(16, os.cpu_count() or 4))
    a = ap.parse_args()

    rows = json.loads(
        (DATA / "vb_corpus.json").read_text(encoding="utf-8"))["rows"]
    sel = set(json.loads(
        (DATA / "vb_selection.json").read_text(encoding="utf-8"))["ids"])
    held = [r for r in rows if r["source"] == "existing"
            and r["id"] not in sel and 8 <= len(r["text"].split()) <= 25]
    rnd = __import__("random").Random(77)
    texts = [r["text"] for r in rnd.sample(held, min(a.n, len(held)))]
    tmp = tempfile.mkdtemp(prefix="vb_gaprate_")
    voices = [s.strip() for s in a.voices.split(",") if s.strip()]

    jobs = [(v, t, os.path.join(tmp, f"{v}_{i}.wav"))
            for v in voices for i, t in enumerate(texts)]
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        list(ex.map(lambda j: L.render(*j), jobs))

    print(f"{len(texts)} held-out lines\n")
    print(f"  {'voice':<10s} {'gaps/sec':>9s} {'median ms':>10s} "
          f"{'p90 ms':>7s} {'edge ms':>8s} {'>100ms':>7s}")
    for v in voices:
        per_sec, durs, edges, longs = [], [], [], 0
        for i in range(len(texts)):
            g = gaps(os.path.join(tmp, f"{v}_{i}.wav"))
            if not g:
                continue
            n, span, ds, es = g
            per_sec.append(n / max(span, 1e-9))
            durs.extend(ds)
            edges.extend(es)
            longs += sum(1 for d in ds if d > 100)
        if not per_sec:
            continue
        ps = np.array(per_sec)
        dd = np.array(durs) if durs else np.array([0.0])
        ee = np.array(edges) if edges else np.array([0.0])
        print(f"  {v:<10s} {np.mean(ps):9.2f} {np.median(dd):10.1f} "
              f"{np.percentile(dd,90):7.1f} {np.median(ee):8.1f} "
              f"{longs:7d}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
