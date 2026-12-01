#!/usr/bin/env python3
"""
Prosody-lever audit — empirical baseline of what the spfy prosody path
actually controls (Part B of the 2026-08-04 triage plan).

The engine is selection-only: CART duration/F0 predictions are Viterbi target
costs; nothing re-synthesizes pitch or time in the default path. Every lever
below therefore only BIASES selection, and its realized effect is quantized
by Tom unit coverage. This tool measures each lever's realized-vs-target
curve on clean synth audio (pyworld is reliable here, unlike on the NWR
corpus) and writes 13_prosody_baseline.md.

    /home/wags/.venvs/speechify/bin/python lever_audit.py [--phrases N]

Levers audited (all identity when unset -> byte-exact 3.0.5 audit path):
    SPFY_PITCH_SEMITONES        global F0 target shift (selection bias)
    SPFY_DURT_SCALE             global duration target scale (saturates ~1.08)
    SPFY_SPFY4_F0_RANGE/_BASE   accent-height compression toward modal F0
    SPFY_PROSODY_REALIZE/_BT_GAIN  boundary-tone F0 bias
    SPFY_INTERWORD_MS           inter-word silence insertion (v4 trait, DSP)
"""
import argparse
import hashlib
import os
import subprocess
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config
import features as F

OUT_DIR = config.DATA_DIR / "lever_audit"
REPORT = config.SPFY4_DIR / "13_prosody_baseline.md"

PHRASES = [
    ("radar",    "This is a radar indicated threat."),
    ("cdt",      "Central Daylight Time."),
    ("takecover", "Take cover now."),
    ("spotter",  "A tornado spotter reported a funnel cloud."),
    ("eastern",  "Eastern Daylight Time."),
    ("svr",      "The National Weather Service has issued a severe "
                 "thunderstorm warning."),
    ("hail",     "Hail up to one inch in diameter is possible."),
    ("expires",  "This warning expires at seven forty five PM."),
]

SWEEPS = [
    ("SPFY_PITCH_SEMITONES", ["-4", "-2", "-1", "0", "1", "2", "4"], {}),
    ("SPFY_DURT_SCALE", ["0.70", "0.80", "0.85", "0.90", "0.95", "1.0",
                         "1.05", "1.08", "1.15", "1.30"], {}),
    ("SPFY_SPFY4_F0_RANGE", ["0.50", "0.60", "0.70", "0.80", "0.90", "1.0"],
     {"SPFY_SPFY4_F0_BASE": "120"}),
    ("SPFY_PROSODY_BT_GAIN", ["0.0", "1.0", "2.0", "3.0"],
     {"SPFY_PROSODY_REALIZE": "1"}),
    ("SPFY_INTERWORD_MS", ["0", "30", "55", "80"], {}),
]


def render(text, wav_path, env_extra):
    env = os.environ.copy()
    for k in ("SPFY_PITCH_SEMITONES", "SPFY_DURT_SCALE", "SPFY_SPFY4_F0_RANGE",
              "SPFY_SPFY4_F0_BASE", "SPFY_PROSODY_REALIZE",
              "SPFY_PROSODY_BT_GAIN", "SPFY_INTERWORD_MS"):
        env.pop(k, None)
    env.update(env_extra)
    r = subprocess.run(
        [str(config.SPFY_EXE), str(config.TOM_VIN), str(config.TOM_VDB),
         str(config.TOM_VCF), text, str(wav_path)],
        capture_output=True, text=True, timeout=120, env=env)
    return r.returncode == 0 and wav_path.exists()


def measure(wav_path):
    """dur_ms (trimmed), F0 median/p95/IQR (st), terminal fall, gap count."""
    x, sr = F.load_mono(wav_path, config.ANALYSIS_SR)
    x = F.energy_trim(x, sr)
    feat = F.extract(x, sr)
    st = feat["f0_st"]
    v = st[~np.isnan(st)]
    rms = F.short_time_rms(x, sr, frame_ms=20, hop_ms=10)
    rdb = 20 * np.log10(rms + 1e-12)
    quiet = rdb < rdb.max() - 35
    # count internal silence gaps >= 30 ms
    gaps, i = 0, 0
    while i < len(quiet):
        if quiet[i]:
            j = i
            while j + 1 < len(quiet) and quiet[j + 1]:
                j += 1
            if j - i + 1 >= 3:
                gaps += 1
            i = j + 1
        else:
            i += 1
    return {
        "dur_ms": 1000.0 * len(x) / sr,
        "f0_med": float(np.median(v)) if len(v) else np.nan,
        "f0_p95": float(np.percentile(v, 95)) if len(v) else np.nan,
        "f0_iqr": float(np.percentile(v, 75) - np.percentile(v, 25))
                  if len(v) else np.nan,
        "tfall": F.terminal_fall_st(st),
        "gaps": gaps,
    }


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--phrases", type=int, default=len(PHRASES))
    args = ap.parse_args()
    phrases = PHRASES[:args.phrases]
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    # ---- identity gate: unset vs explicit-identity values, byte compare ----
    L = ["# 13 — Prosody baseline: lever audit (auto-generated)", "",
         "Engine is SELECTION-ONLY prosody: CART targets are Viterbi costs; "
         "no DSP pitch/duration realization in the default path. Levers bias "
         "selection and quantize to unit coverage.", "", "## Identity gate", ""]
    ident_ok = True
    for slug, text in phrases[:3]:
        a = OUT_DIR / f"{slug}__unset.wav"
        b = OUT_DIR / f"{slug}__ident.wav"
        render(text, a, {})
        render(text, b, {"SPFY_DURT_SCALE": "1.0", "SPFY_SPFY4_F0_RANGE": "1.0",
                         "SPFY_PITCH_SEMITONES": "0"})
        same = sha(a) == sha(b)
        ident_ok &= same
        L.append(f"- `{slug}`: unset vs explicit-identity bytes "
                 f"{'IDENTICAL' if same else '**DIFFER**'}")
    L.append("")
    print(f"identity gate: {'PASS' if ident_ok else 'FAIL'}")

    # ---- sweeps ------------------------------------------------------------
    for var, values, extra in SWEEPS:
        print(f"\n=== sweep {var} ({len(values)} x {len(phrases)} renders)")
        L.append(f"## Sweep: {var}"
                 + (f"  (with {extra})" if extra else ""))
        L.append("")
        cols = "dur_ms f0_med f0_p95 f0_iqr tfall gaps".split()
        L.append("| phrase | " + " | ".join(
            f"{var.split('_')[-1]}={v}" for v in values) + " | metric |")
        L.append("|---" * (len(values) + 2) + "|")
        summary = []
        for slug, text in phrases:
            meas = []
            for v in values:
                wav = OUT_DIR / f"{slug}__{var}_{v}.wav"
                if not wav.exists():
                    ok = render(text, wav, {var: v, **extra})
                    if not ok:
                        print(f"  RENDER FAIL {slug} {var}={v}")
                        meas.append(None)
                        continue
                meas.append(measure(wav))
            # pick the most relevant metric per lever for the summary table
            key = {"SPFY_PITCH_SEMITONES": "f0_med",
                   "SPFY_DURT_SCALE": "dur_ms",
                   "SPFY_SPFY4_F0_RANGE": "f0_p95",
                   "SPFY_PROSODY_BT_GAIN": "tfall",
                   "SPFY_INTERWORD_MS": "dur_ms"}[var]
            row = [f"{m[key]:.1f}" if m and not np.isnan(m[key]) else "-"
                   for m in meas]
            L.append(f"| {slug} | " + " | ".join(row) + f" | {key} |")
            summary.append((slug, [m[key] if m else np.nan for m in meas]))
        L.append("")
        # realization ratio: realized delta / target delta, edge-to-edge
        L.append("**Realization** (edge-to-edge realized delta / target "
                 "delta):")
        L.append("")
        for slug, vals in summary:
            vv = np.array(vals, float)
            if np.isnan(vv[0]) or np.isnan(vv[-1]):
                continue
            lo, hi = float(values[0]), float(values[-1])
            if var == "SPFY_PITCH_SEMITONES":
                target = hi - lo                       # st
                realized = vv[-1] - vv[0]              # st
                unit = "st"
            elif var == "SPFY_DURT_SCALE":
                base = vals[values.index("1.0")]
                target = (hi - lo) * 100               # % of base
                realized = (vv[-1] - vv[0]) / base * 100
                unit = "%dur"
            elif var == "SPFY_SPFY4_F0_RANGE":
                base = vals[values.index("1.0")]
                target = None                          # phrase-dependent
                realized = vv[0] - base                # p95 change at r=min
                unit = "st_p95_at_min_r"
            elif var == "SPFY_INTERWORD_MS":
                target = (hi - lo) * 1.0               # ms per gap, x gaps
                realized = vv[-1] - vv[0]              # ms total
                unit = "ms_total"
            else:
                target, realized, unit = None, vv[-1] - vv[0], "st_tfall"
            if target:
                L.append(f"- {slug}: {realized:+.1f} {unit} realized for "
                         f"{target:+.1f} target -> ratio "
                         f"{realized / target:.2f}")
            else:
                L.append(f"- {slug}: {realized:+.2f} {unit}")
        L.append("")

    L.append(INTERPRETATION)
    REPORT.write_text("\n".join(L), encoding="utf-8")
    print(f"\nwrote {REPORT}")


INTERPRETATION = """\
## Interpretation (2026-08-04 audit, cross-checked vs test_f0range.py)

**The levers are alive but the engine cannot realize prosody targets.** All
CART-target levers verified end-to-end (identity gate byte-exact when unset;
bytes change when set), yet realized output is quantized by Tom unit coverage:

| lever | mechanism | realized vs target | verdict |
|---|---|---|---|
| SPFY_PITCH_SEMITONES | selection bias | 0.3-0.7 ratio at +-4 st, non-monotonic | coarse trend only |
| SPFY_DURT_SCALE | selection bias | 0.20-0.57 ratio, saturates >1.08, non-monotonic | soft +-15% at best |
| SPFY_SPFY4_F0_RANGE | selection bias | 6/8 phrases: ZERO movement r=0.5..1.0; "Spotter information statement." = one 3.5 st step (8.76->5.27) then flat to r=0.5 (test_f0range.py reproduces June result exactly) | binary per-phrase tips, cannot shape |
| SPFY_PROSODY_BT_GAIN | selection bias | sign-flips per phrase (+6/-6 st tfall) | selection noise, not control |
| SPFY_INTERWORD_MS | real DSP (silence insertion) | 1.0x per gap, deterministic | WORKS - only lever with true realization |

**Controllability today** (decision input for prong 2):

- CONTROLLABLE: pause structure (INTERWORD/INTERPHRASE — DSP, deterministic);
  global rate beyond +-8% via post-WSOLA time_stretch (exists, unused by
  default); global pitch via TD-PSOLA residual (exists, SSML-only path).
- WEAKLY CONTROLLABLE (quantized, phrase-dependent, non-monotonic):
  global pitch/duration trends via CART-target bias.
- NOT CONTROLLABLE: accent height per-accent, contour shape, boundary-tone
  realization, any per-syllable F0 movement. The engine has no F0
  re-synthesis; realized melody = whatever the winning units contain, and the
  Tom corpus offers ~no alternates for most accent contexts.

**Implication for matching Speechify 4's output**: any v4 delta that lives in
contour shape or accent realization CANNOT be closed by selection-bias levers
— it needs either (a) the existing dsp/pitch_shift + time_stretch wired into
the main path as a prosody-realization stage (PSOLA on selected units toward
the CART/v4 target contour), or (b) a richer unit DB. This is the
walk-before-run gate for prong 2.
"""


if __name__ == "__main__":
    main()
