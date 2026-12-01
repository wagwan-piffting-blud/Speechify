#!/usr/bin/env python3
"""
Pass 2 (cleaned) — Speechify-4 vs spfy acoustic differential analysis.

For each `cue` target: load the curated Speechify-4 reference clips + the spfy
Tom render of the same text; extract cleaned F0 + RMS + log-mel; time-normalize
onto a grid. Crucially, calibrate every spfy delta against the **within-
Speechify-4 leave-one-out spread** (each ref vs the median of the others), so
the single-vs-averaged and alignment-noise confounds cancel:
  * F0 contour : spfy_RMSE vs the ref-to-ref RMSE floor  -> rmse_ratio (≤1 = spfy
                 indistinguishable from a Speechify-4 instance).
  * peakiness  : spfy F0 IQR vs the distribution of per-instance ref IQRs.
  * timbre     : spfy mean-mel SHAPE distance vs the ref-to-ref-mean floor
                 (unit-DB proxy; channel-confounded — see 06).
Writes plots + `02`/`03` md + `diff_metrics` table.

Run with the venv:  /home/wags/.venvs/speechify/bin/python diff_report.py
"""
import argparse
import sqlite3
import warnings

import numpy as np

import config
import features as F

warnings.filterwarnings("ignore", message="All-NaN slice")
warnings.filterwarnings("ignore", message="Mean of empty slice")

SPFY_DIR = config.DATA_DIR / "spfy"


def loo_floor(rows):
    """Leave-one-out RMSE: each grid row vs the nan-median of the other rows.
    Returns (floor_median, floor_p90, ref_median_contour, iqr_list)."""
    n = rows.shape[0]
    floor, iqrs = [], []
    for i in range(n):
        others = np.delete(rows, i, axis=0)
        med_o = np.nanmedian(others, axis=0)
        floor.append(F.rmse_nan(rows[i], med_o))
        iqrs.append(F.voiced_iqr_st(rows[i]))
    floor = np.array([f for f in floor if not np.isnan(f)])
    fmed = float(np.median(floor)) if len(floor) else np.nan
    fp90 = float(np.percentile(floor, 90)) if len(floor) else np.nan
    return fmed, fp90, np.nanmedian(rows, axis=0), iqrs


def timbre_floor(mels, spfy_mel):
    """LOO mel-shape distance among refs vs spfy-to-ref-mean distance."""
    n = mels.shape[0]
    ref_mean = np.nanmean(mels, axis=0)
    floor = []
    for i in range(n):
        others = np.nanmean(np.delete(mels, i, axis=0), axis=0)
        floor.append(F.mel_shape_dist(mels[i], others))
    fmed = float(np.median(floor)) if floor else np.nan
    spfy_d = F.mel_shape_dist(spfy_mel, ref_mean)
    return spfy_d, fmed


def plot_target(slug, pattern, ref_med, lo, hi, rms_med, spfy_f0, spfy_rms, m):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    tt = np.linspace(0, 1, F.GRID)
    fig, ax = plt.subplots(2, 1, figsize=(12, 7), sharex=True)
    ax[0].fill_between(tt, lo, hi, color="tab:blue", alpha=0.2,
                       label="Speechify-4 ref IQR")
    ax[0].plot(tt, ref_med, color="tab:blue", lw=2, label="Speechify-4 median")
    ax[0].plot(tt, spfy_f0, color="tab:red", lw=2, label="spfy Tom")
    ax[0].set_ylabel("F0 (semitones re 100 Hz)")
    ax[0].set_title(f"{slug}   |   {pattern[:70]}")
    ax[0].legend(loc="best", fontsize=8)
    verdict = "WITHIN ref spread" if m["within_spread"] else "OUTSIDE ref spread"
    ax[0].text(0.01, 0.02,
               f"rate={m['rate_ratio']:.3f}  level_d={m['level_delta_st']:+.2f}st  "
               f"spfy_RMSE={m['spfy_rmse_st']:.2f} vs floor {m['floor_med_st']:.2f} "
               f"(x{m['rmse_ratio']:.2f}, {verdict})  iqr_d={m['iqr_delta_st']:+.2f}st",
               transform=ax[0].transAxes, fontsize=8,
               bbox=dict(fc="white", alpha=0.7))
    rn = lambda a: a / (np.nanmax(a) or 1.0)
    ax[1].plot(tt, rn(rms_med), color="tab:blue", lw=2, label="ref RMS (norm)")
    ax[1].plot(tt, rn(spfy_rms), color="tab:red", lw=2, label="spfy RMS (norm)")
    ax[1].set_ylabel("RMS (norm)")
    ax[1].set_xlabel("normalized time")
    ax[1].legend(loc="best", fontsize=8)
    fig.tight_layout()
    config.PLOTS_DIR.mkdir(parents=True, exist_ok=True)
    fig.savefig(config.PLOTS_DIR / f"diff_{slug}.png", dpi=90)
    plt.close(fig)


def analyze(slug, pattern, cur, min_ref):
    spfy_wav = SPFY_DIR / f"{slug}.wav"
    if not spfy_wav.exists():
        return None, "no_spfy_render"
    rows = cur.execute("SELECT out_path FROM ref_clips WHERE slug=? AND kept=1 "
                       "AND out_path IS NOT NULL", (slug,)).fetchall()
    ref_feats = [F.load_features(p, config.ANALYSIS_SR) for (p,) in rows]
    ref_feats = [r for r in ref_feats if r["L"] >= 10]
    if len(ref_feats) < min_ref:
        return None, f"too_few_refs({len(ref_feats)})"
    spfy = F.load_features(spfy_wav, config.ANALYSIS_SR)

    R = np.vstack([F.resample_grid(r["f0_st"]) for r in ref_feats])
    rms_med = np.nanmedian(np.vstack([F.resample_grid(r["rms"]) for r in ref_feats]), axis=0)
    floor_med, floor_p90, ref_med, ref_iqrs = loo_floor(R)
    lo = np.nanpercentile(R, 25, axis=0)
    hi = np.nanpercentile(R, 75, axis=0)

    spfy_f0 = F.resample_grid(spfy["f0_st"])
    spfy_rms = F.resample_grid(spfy["rms"])
    spfy_rmse = F.rmse_nan(spfy_f0, ref_med)

    mels = np.vstack([r["mean_mel"] for r in ref_feats])
    spfy_timbre, timbre_floor_med = timbre_floor(mels, spfy["mean_mel"])

    ref_iqr_med = float(np.nanmedian(ref_iqrs))
    spfy_iqr = F.voiced_iqr_st(spfy_f0)
    ref_dur = float(np.median([r["dur_ms"] for r in ref_feats]))

    m = {
        "slug": slug, "n_ref": len(ref_feats),
        "ref_dur_ms": ref_dur, "spfy_dur_ms": spfy["dur_ms"],
        "rate_ratio": spfy["dur_ms"] / ref_dur if ref_dur else np.nan,
        "ref_f0_med_st": F.voiced_median_st(ref_med),
        "spfy_f0_med_st": F.voiced_median_st(spfy_f0),
        "level_delta_st": F.voiced_median_st(spfy_f0) - F.voiced_median_st(ref_med),
        "ref_iqr_med_st": ref_iqr_med, "spfy_iqr_st": spfy_iqr,
        "iqr_delta_st": spfy_iqr - ref_iqr_med,
        "spfy_rmse_st": spfy_rmse, "floor_med_st": floor_med, "floor_p90_st": floor_p90,
        "rmse_ratio": spfy_rmse / floor_med if floor_med else np.nan,
        "within_spread": bool(not np.isnan(spfy_rmse) and not np.isnan(floor_p90)
                              and spfy_rmse <= floor_p90),
        "ref_decl": F.decl_slope_st(ref_med), "spfy_decl": F.decl_slope_st(spfy_f0),
        "ref_termfall": F.terminal_fall_st(ref_med),
        "spfy_termfall": F.terminal_fall_st(spfy_f0),
        "spfy_timbre_d": spfy_timbre, "timbre_floor_d": timbre_floor_med,
        "timbre_ratio": spfy_timbre / timbre_floor_med if timbre_floor_med else np.nan,
    }
    m["decl_slope_delta"] = m["spfy_decl"] - m["ref_decl"]
    m["terminal_fall_delta_st"] = m["spfy_termfall"] - m["ref_termfall"]
    plot_target(slug, pattern, ref_med, lo, hi, rms_med, spfy_f0, spfy_rms, m)
    return m, "ok"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--slug")
    ap.add_argument("--min-ref", type=int, default=5)
    args = ap.parse_args()

    con = sqlite3.connect(config.DB_PATH)
    cur = con.cursor()
    if args.slug:
        targets = cur.execute("SELECT slug, pattern FROM targets WHERE slug=?",
                              (args.slug,)).fetchall()
    else:
        targets = cur.execute("SELECT slug, pattern FROM targets WHERE kind='cue' "
                              "ORDER BY count DESC").fetchall()

    metrics = []
    for slug, pattern in targets:
        m, status = analyze(slug, pattern, cur, args.min_ref)
        if m:
            print(f"[{slug}] rate={m['rate_ratio']:.3f} level={m['level_delta_st']:+.2f}st "
                  f"RMSE={m['spfy_rmse_st']:.2f}/floor{m['floor_med_st']:.2f}(x{m['rmse_ratio']:.2f}) "
                  f"iqr_d={m['iqr_delta_st']:+.2f} timbre x{m['timbre_ratio']:.2f} "
                  f"{'IN' if m['within_spread'] else 'OUT'}", flush=True)
            metrics.append(m)
        else:
            print(f"[{slug}] {status}", flush=True)

    if metrics:
        write_metrics_table(cur, metrics)
        con.commit()
        write_md(metrics)
    con.close()
    print(f"\n{len(metrics)} targets analyzed; plots in {config.PLOTS_DIR}")


def write_metrics_table(cur, metrics):
    cur.execute("DROP TABLE IF EXISTS diff_metrics")
    keys = [k for k in metrics[0] if k != "slug"]
    def coltype(k):
        if k == "n_ref":
            return " INTEGER"
        if k == "within_spread":
            return " INTEGER"
        return " REAL"
    coldefs = ", ".join(k + coltype(k) for k in keys)
    cur.execute(f"CREATE TABLE diff_metrics(slug TEXT, {coldefs})")
    allk = ["slug"] + keys
    cur.executemany(
        f"INSERT INTO diff_metrics({','.join(allk)}) VALUES({','.join('?' for _ in allk)})",
        [[int(m[k]) if k == "within_spread" else m[k] for k in allk] for m in metrics])


def _agg(metrics, key):
    vals = [m[key] for m in metrics if not (isinstance(m[key], float) and np.isnan(m[key]))]
    return float(np.median(vals)) if vals else float("nan")


def write_md(metrics):
    f2 = lambda v: "—" if v is None or (isinstance(v, float) and np.isnan(v)) else f"{v:.2f}"
    f3 = lambda v: "—" if v is None or (isinstance(v, float) and np.isnan(v)) else f"{v:.3f}"
    n_in = sum(1 for m in metrics if m["within_spread"])

    L = ["# 02 — F0 / intonation findings\n",
         "_Auto-generated by `diff_report.py` (Pass 2, cleaned). Re-run to refresh._",
         "_Interpretation + caveats + lever implications: see `06_pass2_summary.md`._\n",
         "Calibrated against the within-Speechify-4 leave-one-out spread. `spfy_RMSE` = spfy "
         "F0 contour vs ref median (st); `floor` = median ref-to-ref RMSE; `xRMSE` = ratio "
         "(≤1 ⇒ spfy looks like a Speechify-4 instance). `IN` = spfy_RMSE ≤ ref P90. "
         "`iqr_d` = spfy F0 IQR − median per-instance ref IQR (+ = spfy peakier). "
         f"**{n_in}/{len(metrics)} targets WITHIN the Speechify-4 spread.**\n",
         "| target | n | level_d | spfy_RMSE | floor | xRMSE | IN? | iqr_d | timbre x |",
         "|--------|--:|--:|--:|--:|--:|:--:|--:|--:|"]
    for m in metrics:
        L.append(f"| `{m['slug'][:32]}` | {m['n_ref']} | {f2(m['level_delta_st'])} | "
                 f"{f2(m['spfy_rmse_st'])} | {f2(m['floor_med_st'])} | {f2(m['rmse_ratio'])} | "
                 f"{'IN' if m['within_spread'] else 'out'} | {f2(m['iqr_delta_st'])} | "
                 f"{f2(m['timbre_ratio'])} |")
    L += ["", "## Corpus medians\n",
          f"- targets **within** Speechify-4 spread: **{n_in}/{len(metrics)}**",
          f"- median **level delta**: {f2(_agg(metrics,'level_delta_st'))} st",
          f"- median **xRMSE** (spfy vs ref-to-ref floor): {f2(_agg(metrics,'rmse_ratio'))} "
          "(1.0 = same as a Speechify-4 instance)",
          f"- median **IQR delta** (peakiness): {f2(_agg(metrics,'iqr_delta_st'))} st (+ = spfy peakier)",
          f"- median **timbre ratio** (unit-DB proxy): {f2(_agg(metrics,'timbre_ratio'))} "
          "(~1 = spfy timbre as close as refs are to each other)",
          f"- median **terminal-fall delta**: {f2(_agg(metrics,'terminal_fall_delta_st'))} st",
          f"- median **declination delta**: {f3(_agg(metrics,'decl_slope_delta'))} st/phrase",
          "", "Plots: `data/plots/diff_<target>.png`.\n"]
    (config.SPFY4_DIR / "02_f0_findings.md").write_text("\n".join(L), encoding="utf-8")

    D = ["# 03 — Duration / timing findings\n",
         "_Auto-generated by `diff_report.py` (Pass 2). Re-run to refresh._\n",
         "`rate_ratio` = spfy_dur / Speechify-4_median_dur (both energy-trimmed). "
         ">1 = spfy slower, <1 = spfy faster.\n",
         "| target | n | ref dur (ms) | spfy dur (ms) | rate_ratio |",
         "|--------|--:|--:|--:|--:|"]
    for m in metrics:
        D.append(f"| `{m['slug'][:34]}` | {m['n_ref']} | {m['ref_dur_ms']:.0f} | "
                 f"{m['spfy_dur_ms']:.0f} | {f3(m['rate_ratio'])} |")
    D += ["", "## Corpus median\n",
          f"- median **rate_ratio**: {f3(_agg(metrics,'rate_ratio'))} "
          "(>1 ⇒ spfy slower ⇒ SPFY_DURT_SCALE<1; watch ~1.08 slow-down ceiling).",
          "", "Phrase-final lengthening + pause structure: next iteration.\n"]
    (config.SPFY4_DIR / "03_duration_findings.md").write_text("\n".join(D), encoding="utf-8")


if __name__ == "__main__":
    main()
