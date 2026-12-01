#!/usr/bin/env python3
"""
Phase 1 — voice-quality / source-characteristic study.

The 2026-08-04 single-utterance probe found VE Tom's FORMANTS essentially
identical to Speechify Tom (F1 within 1 Hz) despite sounding audibly older,
which points at the voice SOURCE (phonation) rather than the vocal tract.
This runs that comparison at scale over the text-matched 49-cue set built by
psola_probe.py, across three sources:

    v4  the ear-validated Speechify-4 corpus cues   (off-air, 16 kHz segs)
    s3  spfy renders of the same texts              (clean, 8 kHz)
    ve  Nuance VE Tom renders of the same texts     (clean, 22 kHz)

Everything is brought to 8 kHz; VE is additionally low-passed to 3400 Hz so
the band matches. NOTE we never high-pass at 300 Hz — Tom's F0 is ~115 Hz and
that would delete the fundamental (and break H1-H2 and every F0 measure).

Metrics, with channel-robustness noted because v4 is broadcast audio:
  CPP      cepstral peak prominence (dB) - periodicity/breathiness. ROBUST-ish.
  H1H2     amplitude of 1st minus 2nd harmonic (dB) - open quotient / breathy
           vs pressed. CONFOUNDED by low-frequency channel roll-off; trust
           the s3-vs-ve comparison, treat v4 with suspicion.
  tilt     LTAS slope over 300-3400 Hz (dB/kHz) - source spectral rolloff.
           CONFOUNDED by channel EQ for v4.
  jitter   mean |period-to-period F0 change| (%) - source stability. Needs a
           reliable F0, so v4 values only mean anything on A-tier audio.
  F1-F3    LPC formant medians (Hz) - vocal-tract size. ROBUST.
  f0       median F0 (Hz).

    /home/wags/.venvs/speechify/bin/python voice_quality.py [--limit N]

Writes reveng/spfy4/16_voice_quality.md.
"""
import argparse
import sqlite3
import sys
from math import gcd
from pathlib import Path

import numpy as np
import pyworld as pw
import soundfile as sf
from scipy.linalg import solve_toeplitz
from scipy.signal import butter, resample_poly, sosfiltfilt

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config
import features as F
from psola_probe import top_cues, S3_DIR, VE_DIR

SR = 8000
REPORT = config.SPFY4_DIR / "16_voice_quality.md"
F0_FLOOR, F0_CEIL = 60.0, 200.0          # tight male ceiling; curbs octaves


def load8k(path, lowpass):
    x, sr = sf.read(str(path), dtype="float64")
    if x.ndim > 1:
        x = x.mean(axis=1)
    if sr != SR:
        g = gcd(int(sr), SR)
        x = resample_poly(x, SR // g, sr // g)
    if lowpass:
        sos = butter(6, 3400 / (SR / 2), btype="low", output="sos")
        x = sosfiltfilt(sos, x)
    x = np.ascontiguousarray(x, dtype="float64")
    return F.energy_trim(x, SR)


def track_f0(x):
    f0, t = pw.harvest(x, SR, f0_floor=F0_FLOOR, f0_ceil=F0_CEIL,
                       frame_period=10.0)
    f0 = pw.stonemask(x, f0, t, SR)
    rms = F.short_time_rms(x, SR, frame_ms=20, hop_ms=10)
    L = min(len(f0), len(rms))
    return F.clean_f0_octave(f0[:L], rms[:L]), rms[:L]


def cpp(x, f0):
    """Cepstral peak prominence over voiced frames (dB)."""
    n, hop = 512, 80
    win = np.hanning(n)
    qmin, qmax = int(SR / 200.0), int(SR / 60.0)      # 60-200 Hz quefrency
    vals = []
    for i in range(0, len(x) - n, hop):
        fi = i // hop
        if fi >= len(f0) or f0[fi] <= 0:
            continue
        spec = np.abs(np.fft.rfft(x[i:i + n] * win)) + 1e-12
        ceps = np.abs(np.fft.irfft(np.log(spec)))
        seg = ceps[qmin:qmax]
        if len(seg) < 8:
            continue
        q = np.arange(qmin, qmax)
        a, b = np.polyfit(q, seg, 1)          # regression baseline
        k = int(np.argmax(seg))
        peak = seg[k]
        base = a * q[k] + b
        vals.append(20 * np.log10((peak + 1e-12) / (abs(base) + 1e-12)))
    return float(np.median(vals)) if vals else np.nan


def h1h2(x, f0):
    """H1-H2 in dB: amplitude of the 1st vs 2nd harmonic on voiced frames."""
    n, hop = 1024, 80
    win = np.hanning(n)
    fr = np.fft.rfftfreq(n, 1 / SR)
    out = []
    for i in range(0, len(x) - n, hop):
        fi = i // hop
        if fi >= len(f0) or f0[fi] <= 0:
            continue
        spec = 20 * np.log10(np.abs(np.fft.rfft(x[i:i + n] * win)) + 1e-12)
        a = []
        ok = True
        for h in (1, 2):
            target = f0[fi] * h
            sel = np.abs(fr - target) <= max(15.0, target * 0.12)
            if not sel.any():
                ok = False
                break
            a.append(spec[sel].max())
        if ok:
            out.append(a[0] - a[1])
    return float(np.median(out)) if out else np.nan


def ltas_tilt(x):
    """Slope of the long-term average spectrum, 300-3400 Hz, in dB/kHz."""
    n, hop = 512, 128
    win = np.hanning(n)
    acc = np.zeros(n // 2 + 1)
    cnt = 0
    for i in range(0, len(x) - n, hop):
        seg = x[i:i + n]
        if np.sqrt((seg ** 2).mean()) < 1e-4:
            continue
        acc += np.abs(np.fft.rfft(seg * win)) ** 2
        cnt += 1
    if cnt == 0:
        return np.nan
    db = 10 * np.log10(acc / cnt + 1e-20)
    fr = np.fft.rfftfreq(n, 1 / SR)
    sel = (fr >= 300) & (fr <= 3400)
    a, _ = np.polyfit(fr[sel] / 1000.0, db[sel], 1)
    return float(a)


def jitter(f0):
    v = f0[f0 > 0]
    if len(v) < 10:
        return np.nan
    per = 1.0 / v
    d = np.abs(np.diff(per))
    return float(100.0 * d.mean() / per.mean())


def formants(x, f0):
    fl, hop, order = 200, 80, 10
    pre = np.empty_like(x)
    pre[0] = x[0]
    pre[1:] = x[1:] - 0.97 * x[:-1]
    win = np.hanning(fl)
    got = []
    for i in range(0, len(pre) - fl, hop):
        fi = i // hop
        if fi >= len(f0) or f0[fi] <= 0:
            continue
        seg = pre[i:i + fl] * win
        ac = np.correlate(seg, seg, "full")[fl - 1:fl + order]
        if ac[0] <= 0:
            continue
        try:
            a = solve_toeplitz((ac[:order], ac[:order]), ac[1:order + 1])
        except Exception:
            continue
        r = np.roots(np.concatenate(([1.0], -a)))
        r = r[r.imag > 0]
        fz = np.angle(r) * SR / (2 * np.pi)
        bw = -(SR / np.pi) * np.log(np.abs(r) + 1e-12)
        k = np.sort(fz[(fz > 200) & (fz < 3600) & (bw < 600)])
        if len(k) >= 3:
            got.append(k[:3])
    return np.median(np.array(got), axis=0) if got else np.array(
        [np.nan] * 3)


def analyze(path, lowpass):
    x = load8k(path, lowpass)
    if len(x) < SR // 4:
        return None
    f0, _ = track_f0(x)
    v = f0[f0 > 0]
    if len(v) < 10:
        return None
    fm = formants(x, f0)
    return {"f0": float(np.median(v)), "CPP": cpp(x, f0), "H1H2": h1h2(x, f0),
            "tilt": ltas_tilt(x), "jitter": jitter(f0),
            "F1": fm[0], "F2": fm[1], "F3": fm[2]}


INTERPRETATION = """\
## Interpretation (2026-08-04, 49 matched cues)

**1. VE Tom is NOT acoustically a different person from Speechify Tom.**
At matched band, with no channel confound on either side (both clean synth),
the vocal tract is the same to within ~3%: F1 -7 Hz, F2 +45, F3 -40, F0
-1.3 Hz. The source measures also do not show an "older, worse" voice - VE is
if anything *cleaner*: CPP +1.5 dB (more periodic), jitter -2.1% (more
stable). So the strong perceptual difference the user reports is NOT vocal
aging and NOT phonation decay. The most likely causes are (a) VE is normally
heard at 22 kHz full band vs Speechify's 8 kHz - a large perceptual gap this
band-matched test deliberately removes, (b) prosody, and (c) segmental/unit
inventory differences these global medians cannot see.

CONSEQUENCE FOR THE ARCHITECTURE: using VE as a PROSODY ORACLE carries no
voice-contamination risk - we import a plan, not audio, and the underlying
voice is near-identical anyway. But VE remains unusable as a TIMBRE reference
for ear-based A/B, because perception is the product arbiter and the user
hears it as a different voice regardless of what these metrics say.

**2. The S4-vs-S3 column is NOT trustworthy for tract measures.** Raw LPC on
off-air audio is biased by the NWR chain (low-end roll-off pushes F1 up,
high-end roll-off pulls F2/F3 down) - exactly the pattern seen (F1 +116,
F2 -218, F3 -398). Earlier channel-normalised work (CMS-MFCC, which cancels a
fixed channel filter) put v4's F2 within 7 Hz of S3. That evidence is better
than this. To settle S4-vs-S3 properly, phase 1 still needs a
channel-normalised pass; do NOT conclude a timbre difference from this table.

**3. The robust S4 finding is REGULARISATION, and it is evidence for a
realization stage.** Two measures survive the channel caveat because they
describe stability rather than spectrum:
  - F0 inter-cue IQR: S4 **0.4 Hz** vs S3 10.6 Hz
  - jitter: S3 7.4% > VE 5.3% > S4 **2.7%**
The ordering is the point. VE, which definitely runs PSOLA, is smoother than
selection-only S3; S4 is smoother still. A concatenative engine that only
*selects* units inherits the period irregularity of its joins - it cannot
produce a track this smooth. (Caveat: broadcast compression can also reduce
measured jitter, so this is supporting evidence, not proof.)

CONSEQUENCE: this independently corroborates the psola_probe finding that
matching S4 requires signal-side F0 realization, and therefore supports
proceeding to the per-unit epoch/PSOLA work.
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    con = sqlite3.connect(config.DB_PATH)
    cues = top_cues(con)
    con.close()
    if args.limit:
        cues = cues[:args.limit]

    rows = {"v4": [], "s3": [], "ve": []}
    n_pairs = 0
    for cue_id, _text, seg in cues:
        paths = {"v4": (Path(seg), False),
                 "s3": (S3_DIR / f"{cue_id}.wav", False),
                 "ve": (VE_DIR / f"{cue_id}.wav", True)}
        if not all(p.exists() for p, _ in paths.values()):
            continue
        got = {}
        for k, (p, lp) in paths.items():
            r = analyze(p, lp)
            if r:
                got[k] = r
        if len(got) == 3:
            n_pairs += 1
            for k, r in got.items():
                rows[k].append(r)

    METRICS = ["f0", "CPP", "H1H2", "tilt", "jitter", "F1", "F2", "F3"]
    LABEL = {"v4": "Speechify 4 (corpus, off-air)",
             "s3": "Speechify 3 (spfy, clean)",
             "ve": "Nuance VE Tom (clean, band-matched)"}

    L = ["# 16 - Voice quality / source characteristics (phase 1)", "",
         f"Text-matched cues analysed in all three sources: **{n_pairs}**.",
         "All at 8 kHz; VE additionally low-passed to 3400 Hz. Values are",
         "medians across cues, with the inter-cue IQR in brackets.", "",
         "| metric | " + " | ".join(LABEL[k] for k in ("v4", "s3", "ve"))
         + " |", "|---|---|---|---|"]
    stat = {}
    for m in METRICS:
        cells = []
        for k in ("v4", "s3", "ve"):
            vals = np.array([r[m] for r in rows[k]
                             if r[m] is not None and not np.isnan(r[m])])
            if len(vals) == 0:
                cells.append("-")
                continue
            med = float(np.median(vals))
            iqr = float(np.percentile(vals, 75) - np.percentile(vals, 25))
            stat[(k, m)] = med
            cells.append(f"{med:.1f} [{iqr:.1f}]")
        L.append(f"| {m} | " + " | ".join(cells) + " |")
    L.append("")

    def delta(m, a, b):
        if (a, m) in stat and (b, m) in stat:
            return stat[(a, m)] - stat[(b, m)]
        return float("nan")

    L.append("## Deltas that matter")
    L.append("")
    L.append("**VE vs S3** (both clean synth - no channel confound, so this")
    L.append("isolates the 2010-vs-2003 recording difference):")
    L.append("")
    for m in METRICS:
        L.append(f"- {m}: {delta(m, 've', 's3'):+.1f}")
    L.append("")
    L.append("**S4 vs S3** (product-relevant, but v4 is off-air so tilt/H1H2/")
    L.append("CPP carry channel effects - formants and f0 are the trustworthy")
    L.append("rows):")
    L.append("")
    for m in METRICS:
        L.append(f"- {m}: {delta(m, 'v4', 's3'):+.1f}")
    L.append("")
    L.append(INTERPRETATION)
    REPORT.write_text("\n".join(L), encoding="utf-8")
    print("\n".join(L[:40]))
    print(f"\nwrote {REPORT}")


if __name__ == "__main__":
    main()
