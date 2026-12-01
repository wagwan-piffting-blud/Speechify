#!/usr/bin/env python3
"""
Corpus quality triage — stage 3 of 3 (scoring, tiers, report).

Merges the stage-1 (triage_scan) and stage-2 (triage_crepe) metrics:
  1. computes pyworld-vs-CREPE tracker agreement per cue from the saved npy
     tracks and rolls it up per file;
  2. derives fit_f0 / fit_formant / fit_timing / fit_listen scores (0-100)
     and A/B/C/F tiers (X = ungraded, no cue metrics);
  3. applies hard gates (skip signature) and suspect flags (clip rail);
  4. --report writes reveng/spfy4/12_quality_triage.md.

    /home/wags/.venvs/speechify/bin/python triage_score.py            # score
    ... triage_score.py --calibrate     # print the verified-refs table
    ... triage_score.py --report        # also write the md report
    ... triage_score.py --purge-segs    # delete segment WAV/npy cache

All anchors live in CALIB below, tuned on the 10 user-verified refs
(data/v4_verified_refs.md) — see 12_quality_triage.md for the frozen values
and the documented detector limitations.
"""
import argparse
import sqlite3
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config
from triage_scan import CAL_REFS, SEGS_DIR

REPORT_PATH = config.SPFY4_DIR / "12_quality_triage.md"

# Anchors: nrm(v, lo, hi) maps lo->0, hi->1 (clipped). "1-" reverses.
# Tuned 2026-08-04 on the 10 user-verified calibration refs.
CALIB = {
    "crepe_vf":   (0.15, 0.60),   # CREPE voiced frac: 18% bad refs / 54% clean
    "pw_vf":      (0.15, 0.70),
    "agree":      (20.0, 120.0),  # pw-vs-crepe agreement, cents (lower better)
    "oct":        (0.02, 0.15),   # pyworld octave-jump rate (lower better)
    "fff":        (0.30, 0.95),   # formant frames yielding >=2 stable roots
    "f2j":        (40.0, 250.0),  # F2 adjacent-frame jitter Hz (lower better)
    "snr_fmt":    (8.0, 30.0),
    "humharm":    (3.0, 15.0),    # hum harmonics sit in F1 territory
    "cue_gap":    (0.02, 0.13),   # cue-interior deep-gap fraction (lower)
    "pump":       (4.0, 12.0),
    "nf_stab":    (5.0, 40.0),
    "snr_tim":    (5.0, 18.0),
    # fit_listen terms — RECALIBRATED 2026-08-04 after the round-2 worksheet
    # (14_listen_worksheet.md): hum FUNDAMENTAL is barely audible on
    # narrowband NWR speech (KWO35 ear-A was scored 35 off a 19 dB hum line)
    # -> score hum HARMONICS instead; noise floor near peak is very audible
    # (KHA53 ear-D scored 55 with floor at -10 dB re peak) -> new nf term;
    # tape wow is very audible (WXM56 ear-F scored 75 with 200-cent drift)
    # -> new wow term + hard cap; pump barely matters -> demoted.
    "snr_lis":    (8.0, 35.0),
    "nf_lis":     (-40.0, -12.0), # noise floor re peak (lower=better)
    "wow":        (40.0, 180.0),  # f0_med_drift_cents (lower=better)
    "humharm_lis": (8.0, 25.0),
    "pump_lis":   (6.0, 18.0),
    "bw":         (2500.0, 5500.0),
}
WOW_CAP_CENTS = 180.0   # drift beyond this (with reliable voicing) = warble
WOW_MIN_PWVF = 0.25     # ...but the drift proxy is junk below this voicing
TIER_A, TIER_B, TIER_C = 75.0, 55.0, 35.0
# Hard skip gate (KZZ43 signature; compound because no single metric separates
# recorder skips from encoder-gated pauses on ultra-clean direct recordings):
SKIP_DROP_MIN = 10.0
SKIP_GAP_MIN = 0.08
# Clip-suspect flag (human spot-listen queue; NOT a hard gate — ear-perfect
# WNG644 rails its SAME/1050 tones just like discard-grade WXM71):
CLIP_SUSPECT_RATE = 2e-5
CLIP_SUSPECT_PILE = 3.0


def nrm(v, lo, hi):
    if v is None:
        return None
    return float(np.clip((v - lo) / (hi - lo), 0.0, 1.0))


def wsum(terms):
    """Weighted sum over (weight, value01) pairs, renormalized over the terms
    whose value is not None. Returns 0-100 or None if nothing is measurable."""
    avail = [(w, v) for w, v in terms if v is not None]
    if not avail:
        return None
    tw = sum(w for w, _ in avail)
    return 100.0 * sum(w * v for w, v in avail) / tw


def tier_of(score):
    if score is None:
        return "X"
    if score >= TIER_A:
        return "A"
    if score >= TIER_B:
        return "B"
    if score >= TIER_C:
        return "C"
    return "F"


def cap(tier, worst):
    order = "ABCFX"
    if tier == "X":
        return tier
    return worst if order.index(tier) < order.index(worst) else tier


# --------------------- stage 2.5: tracker agreement -------------------------

def compute_agreement(con):
    rows = con.execute(
        "SELECT cue_id, seg_path FROM cue_quality "
        "WHERE crepe_done=1 AND f0_agree_cents IS NULL "
        "AND seg_path IS NOT NULL").fetchall()
    n_done = 0
    for cue_id, seg_path in rows:
        base = Path(seg_path).with_suffix("")
        pw_p = Path(str(base) + ".pw.npy")
        cr_p = Path(str(base) + ".crepe.npy")
        if not pw_p.exists() or not cr_p.exists():
            continue
        pw_f0 = np.load(pw_p)[::2]                 # 5 ms grid -> 10 ms
        cr = np.load(cr_p)
        f0c, pd = cr[0], cr[1]
        L = min(len(pw_f0), len(f0c))
        if L < 20:
            continue
        pw_f0, f0c, pd = pw_f0[:L], f0c[:L], pd[:L]
        pw_v = pw_f0 > 0
        cr_v = pd > 0.5
        either = pw_v | cr_v
        both = pw_v & cr_v
        bvf = float(both.sum() / either.sum()) if either.any() else None
        agree = None
        if both.sum() >= 10:
            cents = 1200.0 * np.abs(np.log2(pw_f0[both] / f0c[both]))
            agree = float(np.median(cents))
        con.execute("UPDATE cue_quality SET f0_agree_cents=?, "
                    "both_voiced_frac=? WHERE cue_id=?", (agree, bvf, cue_id))
        n_done += 1
    con.commit()
    return n_done


def rollup_crepe(con):
    """Aggregate cue-level CREPE/agreement medians into file_quality."""
    per_file = {}
    for apath, cvf, agr, bvf in con.execute(
            "SELECT audio_path, crepe_voiced_frac, f0_agree_cents, "
            "both_voiced_frac FROM cue_quality WHERE crepe_done=1"):
        d = per_file.setdefault(apath, ([], [], []))
        if cvf is not None:
            d[0].append(cvf)
        if agr is not None:
            d[1].append(agr)
        if bvf is not None:
            d[2].append(bvf)
    med = lambda v: float(np.median(v)) if v else None
    for apath, (cvfs, agrs, bvfs) in per_file.items():
        con.execute(
            "UPDATE file_quality SET crepe_voiced_frac=?, f0_agree_cents=?, "
            "both_voiced_frac=? WHERE audio_path=?",
            (med(cvfs), med(agrs), med(bvfs), apath))
    # Recompute the wow proxy ROBUSTLY (MAD, matching triage_scan's current
    # formula) so DBs scanned with the old std formula heal without a rescan:
    # std is poisoned by single pyworld octave-sag cues.
    for apath, in con.execute(
            "SELECT DISTINCT audio_path FROM cue_quality"):
        meds = [r[0] for r in con.execute(
            "SELECT pw_f0_med_hz FROM cue_quality WHERE audio_path=? "
            "AND pw_f0_med_hz IS NOT NULL", (apath,))]
        if len(meds) < 3:
            continue
        lg = np.log2(np.array(meds) / np.median(meds))
        drift = float(1200 * 1.4826 * np.median(np.abs(lg - np.median(lg))))
        con.execute("UPDATE file_quality SET f0_med_drift_cents=? "
                    "WHERE audio_path=?", (drift, apath))
    con.commit()


# ------------------------------- scoring ------------------------------------

def score_file(r):
    """r = dict of file_quality row. Returns dict of fits/tiers/flags."""
    c = CALIB
    fit_f0 = wsum([
        (0.45, nrm(r["crepe_voiced_frac"], *c["crepe_vf"])),
        (0.25, nrm(r["pw_voiced_frac"], *c["pw_vf"])),
        (0.20, None if r["f0_agree_cents"] is None
               else 1 - nrm(r["f0_agree_cents"], *c["agree"])),
        (0.10, None if r["pw_oct_jump_rate"] is None
               else 1 - nrm(r["pw_oct_jump_rate"], *c["oct"])),
    ]) if r["n_cues_sampled"] else None

    fit_formant = None
    if r["n_cues_sampled"]:
        fit_formant = wsum([
            (0.35, nrm(r["formant_frame_frac"], *c["fff"])),
            (0.25, None if r["f2_jitter_hz"] is None
                   else 1 - nrm(r["f2_jitter_hz"], *c["f2j"])),
            (0.25, nrm(r["snr_db"], *c["snr_fmt"])),
            (0.15, None if r["hum_harm_db"] is None
                   else 1 - nrm(r["hum_harm_db"], *c["humharm"])),
        ])
        if (fit_formant is not None and r["bandwidth_hz"] is not None
                and r["bandwidth_hz"] < 3200):
            fit_formant = min(fit_formant, 40.0)

    fit_timing = wsum([
        (0.30, None if r["cue_gap_frac"] is None
               else 1 - nrm(r["cue_gap_frac"], *c["cue_gap"])),
        (0.20, None if r["pump_db"] is None
               else 1 - nrm(r["pump_db"], *c["pump"])),
        (0.20, None if r["nf_stability_db"] is None
               else 1 - nrm(r["nf_stability_db"], *c["nf_stab"])),
        (0.30, nrm(r["snr_db"], *c["snr_tim"])),
    ])

    wow_ok = (r["f0_med_drift_cents"] is not None
              and (r["pw_voiced_frac"] or 0) >= WOW_MIN_PWVF)
    fit_listen = wsum([
        (0.30, nrm(r["snr_db"], *c["snr_lis"])),
        (0.15, None if r["noise_floor_db"] is None
               else 1 - nrm(r["noise_floor_db"], *c["nf_lis"])),
        (0.15, None if r["cue_gap_frac"] is None
               else 1 - nrm(r["cue_gap_frac"], *c["cue_gap"])),
        (0.15, nrm(r["bandwidth_hz"], *c["bw"])),
        (0.10, (1 - nrm(r["f0_med_drift_cents"], *c["wow"]))
               if wow_ok else None),
        (0.10, None if r["hum_harm_db"] is None
               else 1 - nrm(r["hum_harm_db"], *c["humharm_lis"])),
        (0.05, None if r["pump_db"] is None
               else 1 - nrm(r["pump_db"], *c["pump_lis"])),
    ])
    if (fit_listen is not None and wow_ok
            and r["f0_med_drift_cents"] > WOW_CAP_CENTS):
        fit_listen = min(fit_listen, 30.0)

    tiers = {k: tier_of(v) for k, v in
             (("f0", fit_f0), ("formant", fit_formant),
              ("timing", fit_timing), ("listen", fit_listen))}

    # Hard skip gate (compound KZZ43 signature).
    skip = (r["drop_periodic"] == 1
            and (r["dropout_per_min"] or 0) > SKIP_DROP_MIN
            and (r["cue_gap_frac"] or 0) > SKIP_GAP_MIN)
    if skip:
        fit_timing = min(fit_timing or 0, 20.0)
        fit_f0 = min(fit_f0, 34.0) if fit_f0 is not None else None
        fit_listen = min(fit_listen or 0, 34.0)
        tiers["timing"] = "F"
        tiers["f0"] = cap(tiers["f0"], "F")
        tiers["listen"] = cap(tiers["listen"], "F")

    clip_suspect = ((r["clip_rate"] or 0) >= CLIP_SUSPECT_RATE
                    and (r["clip_pileup"] or 0) >= CLIP_SUSPECT_PILE)
    return {"fit_f0": fit_f0, "fit_formant": fit_formant,
            "fit_timing": fit_timing, "fit_listen": fit_listen,
            "tier_f0": tiers["f0"], "tier_formant": tiers["formant"],
            "tier_timing": tiers["timing"], "tier_listen": tiers["listen"],
            "skip": int(skip), "clip_suspect": int(clip_suspect)}


COLS = ("audio_path", "snr_db", "noise_floor_db", "bandwidth_hz",
        "hf_speech_pct", "hf_silence_pct", "clip_rate", "clip_pileup",
        "speech_clip_rate", "tone_pct", "flux_spikes_per_min", "hum_db",
        "hum_harm_db", "hum_drift_cents", "rumble_db", "dropout_per_min",
        "drop_periodic", "pump_db", "nf_stability_db", "n_cues_sampled",
        "cue_src", "pw_voiced_frac", "pw_oct_jump_rate", "crepe_voiced_frac",
        "f0_agree_cents", "both_voiced_frac", "f0_med_hz",
        "f0_med_drift_cents", "formant_frame_frac", "f1_jitter_hz",
        "f2_jitter_hz", "cue_gap_frac", "cue_gap_events", "error")


def load_rows(con):
    cur = con.execute("SELECT " + ",".join(COLS) + " FROM file_quality")
    return [dict(zip(COLS, row)) for row in cur.fetchall()]


def apply_scores(con):
    rows = load_rows(con)
    n = 0
    for r in rows:
        if r["error"]:
            continue
        s = score_file(r)
        con.execute(
            """UPDATE file_quality SET fit_f0=?, fit_formant=?, fit_timing=?,
               fit_listen=?, tier_f0=?, tier_formant=?, tier_timing=?,
               tier_listen=? WHERE audio_path=?""",
            (s["fit_f0"], s["fit_formant"], s["fit_timing"], s["fit_listen"],
             s["tier_f0"], s["tier_formant"], s["tier_timing"],
             s["tier_listen"], r["audio_path"]))
        n += 1
    con.commit()
    return n


# ------------------------------ calibrate -----------------------------------

def print_calibration(con):
    print(f"{'verdict':8} {'file':30} {'f0':>5} {'fmt':>5} {'tim':>5} "
          f"{'lis':>5}  tiers  skip clip")
    for pat, verdict in CAL_REFS:
        row = con.execute(
            "SELECT " + ",".join(COLS) + " FROM file_quality WHERE audio_path "
            "IN (SELECT audio_path FROM audio_files WHERE basename LIKE ?)",
            (pat,)).fetchone()
        if not row:
            print(f"{verdict:8} MISSING {pat}")
            continue
        r = dict(zip(COLS, row))
        s = score_file(r)
        name = Path(r["audio_path"]).name[:30]
        fm = lambda v: f"{v:5.0f}" if v is not None else "    -"
        print(f"{verdict:8} {name:30} {fm(s['fit_f0'])} {fm(s['fit_formant'])} "
              f"{fm(s['fit_timing'])} {fm(s['fit_listen'])}  "
              f"{s['tier_f0']}{s['tier_formant']}{s['tier_timing']}"
              f"{s['tier_listen']}   {s['skip']}    {s['clip_suspect']}")


# ------------------------------- report -------------------------------------

def write_report(con):
    rows = [r for r in load_rows(con) if not r["error"]]
    scored = []
    for r in rows:
        s = score_file(r)
        s["r"] = r
        scored.append(s)
    L = ["# 12 — Corpus quality triage (auto-generated by triage_score.py)",
         "",
         f"Files scored: {len(scored)} (of "
         f"{con.execute('SELECT COUNT(*) FROM file_quality').fetchone()[0]}"
         " scanned rows)", ""]

    L.append("## Tier histograms")
    L.append("")
    L.append("| axis | A | B | C | F | X |")
    L.append("|---|---|---|---|---|---|")
    for axis in ("f0", "formant", "timing", "listen"):
        cnt = {t: 0 for t in "ABCFX"}
        for s in scored:
            cnt[s[f"tier_{axis}"]] += 1
        L.append(f"| fit_{axis} | " +
                 " | ".join(str(cnt[t]) for t in "ABCFX") + " |")
    L.append("")

    n_skip = sum(s["skip"] for s in scored)
    n_clip = sum(s["clip_suspect"] for s in scored)
    L.append(f"## Integrity flags")
    L.append("")
    L.append(f"- skip-gated (KZZ43 signature): **{n_skip}**")
    L.append(f"- clip-suspect (rail + pile-up; HUMAN SPOT-LISTEN QUEUE — "
             f"rails can be tones-only, see WNG644): **{n_clip}**")
    L.append("")
    if n_clip:
        L.append("### Clip-suspect queue")
        L.append("")
        for s in scored:
            if s["clip_suspect"]:
                r = s["r"]
                L.append(f"- `{r['audio_path']}` rate={r['clip_rate']:.2e} "
                         f"pileup={r['clip_pileup']:.1f}")
        L.append("")
    if n_skip:
        L.append("### Skip-gated files")
        L.append("")
        for s in scored:
            if s["skip"]:
                r = s["r"]
                L.append(f"- `{r['audio_path']}` drops/min="
                         f"{r['dropout_per_min']:.0f} "
                         f"cue_gap={r['cue_gap_frac']:.2f}")
        L.append("")

    for axis, label in (("f0", "F0/intonation"), ("formant", "formant/vowel"),
                        ("timing", "timing/pause"), ("listen", "listening")):
        top = sorted((s for s in scored if s[f"fit_{axis}"] is not None),
                     key=lambda s: -s[f"fit_{axis}"])[:25]
        L.append(f"## Top 25 — {label} (fit_{axis})")
        L.append("")
        for s in top:
            r = s["r"]
            L.append(f"- {s[f'fit_{axis}']:.0f} `{r['audio_path']}` "
                     f"(snr {r['snr_db']:.0f} dB, crepe_vf "
                     f"{r['crepe_voiced_frac'] if r['crepe_voiced_frac'] is not None else '-'}, "
                     f"bw {r['bandwidth_hz']:.0f})")
        L.append("")

    L.append("## Per-state tier_listen breakdown")
    L.append("")
    states = {}
    for s in scored:
        st = con.execute("SELECT state FROM audio_files WHERE audio_path=?",
                         (s["r"]["audio_path"],)).fetchone()
        st = st[0] if st else "?"
        states.setdefault(st, {t: 0 for t in "ABCFX"})
        states[st][s["tier_listen"]] += 1
    L.append("| state | A | B | C | F | X |")
    L.append("|---|---|---|---|---|---|")
    for st in sorted(states):
        c = states[st]
        L.append(f"| {st} | " + " | ".join(str(c[t]) for t in "ABCFX") + " |")
    L.append("")

    L.append("## Frozen calibration (10 user-verified refs)")
    L.append("")
    L.append("See `tools/triage_score.py` CALIB dict. Documented limitations:")
    L.append("- WXM71-class audible speech distortion (overdriven chain, no")
    L.append("  digital rail) is NOT machine-detectable by amplitude, crest,")
    L.append("  kurtosis, or HF-splatter metrics — hence the clip-suspect")
    L.append("  HUMAN queue instead of a hard gate.")
    L.append("- The skip gate is a compound signature (periodic deep gaps +")
    L.append("  corrupted cue interiors) calibrated on one known-bad file;")
    L.append("  spot-listen a sample of gated files after the full run.")
    L.append("- fit_f0 top tier is intentionally rare: ear-perfect refs can")
    L.append("  still be F0-hostile (KHB36 pw_vf 0.19). Only KAD94-class")
    L.append("  direct recordings support trustworthy pitch tracking.")
    REPORT_PATH.write_text("\n".join(L), encoding="utf-8")
    print(f"wrote {REPORT_PATH}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--calibrate", action="store_true")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--purge-segs", action="store_true")
    args = ap.parse_args()

    con = sqlite3.connect(config.DB_PATH)
    n_agree = compute_agreement(con)
    rollup_crepe(con)
    n_scored = apply_scores(con)
    print(f"agreement computed for {n_agree} cues; scored {n_scored} files")

    if args.calibrate:
        print_calibration(con)
    if args.report:
        write_report(con)
    if args.purge_segs:
        import shutil
        if SEGS_DIR.exists():
            shutil.rmtree(SEGS_DIR)
            print(f"purged {SEGS_DIR}")
    con.close()


if __name__ == "__main__":
    main()
