#!/usr/bin/env python3
"""
Pass 2b — pitch-accent height diagnostic.

User's ear: spfy realizes pitch accents (H*) too HIGH — e.g. "spotter" peaks
much higher in spfy than the flatter v4. The whole-phrase contour metric (Pass 2)
smooths this local peak away. This measures the F0 *upper excursion*
(p95 − median, semitones) of voiced F0 per phrase — how far accent peaks rise
above the baseline — for the spfy render vs the median over v4 ref clips. If spfy's
excursion is systematically larger, accents are too high → an F0-range/accent
compression lever is warranted.

Run with the analysis venv (NEVER pipe via `python -`; that hangs here):
    /home/wags/.venvs/speechify/bin/python accent_diag.py
    ...                                        accent_diag.py --slug <slug>
"""
import argparse
import sqlite3

import numpy as np

import config
import features as F


def excursion(f0_st, hi=95, lo=50):
    v = f0_st[~np.isnan(f0_st)]
    return (np.percentile(v, hi) - np.percentile(v, lo)) if len(v) > 5 else np.nan


def peak(f0_st, p=95):
    v = f0_st[~np.isnan(f0_st)]
    return np.percentile(v, p) if len(v) > 5 else np.nan


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--slug")
    args = ap.parse_args()
    con = sqlite3.connect(config.DB_PATH)
    if args.slug:
        targets = con.execute("SELECT slug,pattern FROM targets WHERE slug=?",
                              (args.slug,)).fetchall()
    else:
        targets = con.execute("SELECT slug,pattern FROM targets WHERE kind='cue' "
                              "ORDER BY count DESC").fetchall()

    rows = []
    for slug, _pat in targets:
        sp = F.load_features(config.DATA_DIR / "spfy" / f"{slug}.wav",
                             config.ANALYSIS_SR)
        es, ps = excursion(sp["f0_st"]), peak(sp["f0_st"])
        refp = [p for (p,) in con.execute(
            "SELECT out_path FROM ref_clips WHERE slug=? AND kept=1 AND "
            "out_path IS NOT NULL", (slug,))]
        rf = [F.load_features(p, config.ANALYSIS_SR)["f0_st"] for p in refp]
        er = np.nanmedian([excursion(r) for r in rf]) if rf else np.nan
        pr = np.nanmedian([peak(r) for r in rf]) if rf else np.nan
        rows.append((slug, es, er, es - er, ps, pr))
    con.close()

    rows.sort(key=lambda r: -(r[3] if not np.isnan(r[3]) else -9))
    print(f"{'target':34} spfy_exc v4_exc  d_exc | spfy_pk v4_pk  d_pk (st)")
    for slug, es, er, d, ps, pr in rows:
        print(f"  {slug[:32]:32} {es:6.2f} {er:6.2f} {d:+6.2f} | "
              f"{ps:6.2f} {pr:6.2f} {ps - pr:+6.2f}")
    ds = [r[3] for r in rows if not np.isnan(r[3])]
    dp = [r[4] - r[5] for r in rows if not np.isnan(r[4] - r[5])]
    print(f"\nmedian upper-excursion delta (spfy - v4): {np.median(ds):+.2f} st  "
          f"({sum(1 for d in ds if d > 0)}/{len(ds)} phrases spfy higher)")
    print(f"median peak (p95) delta (spfy - v4):      {np.median(dp):+.2f} st  "
          f"({sum(1 for d in dp if d > 0)}/{len(dp)} phrases spfy higher)")


if __name__ == "__main__":
    main()
