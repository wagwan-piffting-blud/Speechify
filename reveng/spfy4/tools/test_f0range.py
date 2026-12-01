#!/usr/bin/env python3
"""
Pass 3 prototype test — measure the SPFY_SPFY4_F0_RANGE lever on accent peak
height for one phrase vs the Speechify-4 target. Synthesizes the phrase at
several r values (selection-driven F0-range compression) and reports the peak
F0 (p95, st), how far it is from the v4 peak, the median, and duration.

Run with the analysis venv (synth exe + pyworld both needed):
    /home/wags/.venvs/speechify/bin/python test_f0range.py --slug <slug>
    ...  test_f0range.py --slug <slug> --rvals 1.0,0.8,0.65,0.5 --base 120
"""
import argparse
import os
import sqlite3
import subprocess
import tempfile

import numpy as np

import config
import features as F


def synth(text, out, r, base):
    env = dict(os.environ)
    if r is not None and r != 1.0:
        env["SPFY_SPFY4_F0_RANGE"] = str(r)
    if base:
        env["SPFY_SPFY4_F0_BASE"] = str(base)
    subprocess.run([str(config.SPFY_EXE), str(config.TOM_VIN), str(config.TOM_VDB),
                    str(config.TOM_VCF), text, out],
                   env=env, capture_output=True, text=True, timeout=120)


def peak_stats(path):
    f = F.load_features(path, config.ANALYSIS_SR)
    v = f["f0_st"][~np.isnan(f["f0_st"])]
    if len(v) <= 5:
        return np.nan, np.nan, f["dur_ms"]
    return np.percentile(v, 95), np.percentile(v, 50), f["dur_ms"]


def v4_peak(cur, slug):
    refp = [p for (p,) in cur.execute(
        "SELECT out_path FROM ref_clips WHERE slug=? AND kept=1 AND "
        "out_path IS NOT NULL", (slug,))]
    return float(np.nanmedian([peak_stats(p)[0] for p in refp])) if refp else np.nan


def run_all(cur, r, base):
    """Synthesize every cue target at one r; report peak delta vs v4 + aggregate."""
    targets = cur.execute("SELECT slug, pattern FROM targets WHERE kind='cue' "
                          "ORDER BY count DESC").fetchall()
    deltas = []
    print(f"r={r}  base={base or 120.0} Hz\n")
    print(f"{'target':34} spfy_pk  v4_pk   delta")
    with tempfile.TemporaryDirectory() as td:
        for slug, text in targets:
            out = os.path.join(td, "o.wav")
            synth(text, out, r, base)
            pk = peak_stats(out)[0]
            vp = v4_peak(cur, slug)
            d = pk - vp
            deltas.append(d)
            print(f"  {slug[:32]:32} {pk:6.2f} {vp:6.2f} {d:+7.2f}")
    ds = [d for d in deltas if not np.isnan(d)]
    print(f"\nr={r}: median peak delta (spfy - v4) = {np.median(ds):+.2f} st  "
          f"({sum(1 for d in ds if d > 0)}/{len(ds)} still higher)   [baseline was +1.06]")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--slug")
    ap.add_argument("--rvals", default="1.0,0.8,0.65,0.5")
    ap.add_argument("--all", action="store_true",
                    help="synth ALL cue targets at the first --rvals value")
    ap.add_argument("--base", type=float, default=None)
    args = ap.parse_args()

    con = sqlite3.connect(config.DB_PATH)
    if args.all:
        run_all(con.cursor(), float(args.rvals.split(",")[0]), args.base)
        con.close()
        return
    text = con.execute("SELECT pattern FROM targets WHERE slug=?",
                       (args.slug,)).fetchone()[0]
    refp = [p for (p,) in con.execute(
        "SELECT out_path FROM ref_clips WHERE slug=? AND kept=1 AND "
        "out_path IS NOT NULL", (args.slug,))]
    con.close()

    rp = [peak_stats(p) for p in refp]
    v4_pk = np.nanmedian([a for a, _, _ in rp])
    v4_med = np.nanmedian([b for _, b, _ in rp])
    v4_dur = np.nanmedian([d for _, _, d in rp])
    print(f"phrase: {text!r}")
    print(f"v4 target:  peak(p95)={v4_pk:.2f}st  median={v4_med:.2f}st  dur={v4_dur:.0f}ms")
    print(f"base={args.base or 120.0} Hz\n")
    print(f"{'r':>5} {'peak_st':>8} {'vs_v4':>7} {'median':>7} {'dur_ms':>7}")
    with tempfile.TemporaryDirectory() as td:
        for r in [float(x) for x in args.rvals.split(",")]:
            out = os.path.join(td, f"r{r}.wav")
            synth(text, out, r, args.base)
            pk, md, dur = peak_stats(out)
            print(f"{r:5.2f} {pk:8.2f} {pk - v4_pk:+7.2f} {md:7.2f} {dur:7.0f}")


if __name__ == "__main__":
    main()
