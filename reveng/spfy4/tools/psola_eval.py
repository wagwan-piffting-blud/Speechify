#!/usr/bin/env python3
"""
Phase 3 QC, done properly: grade the DOWNSTREAM PSOLA result, not the epochs.

There is no laryngograph ground truth for this voice and never will be, so any
direct epoch metric is an unvalidatable proxy - and three of mine were wrong
(identity-resynthesis is identity by construction; cycle_corr is insensitive,
scoring ~0.65 on both pristine 22 kHz speech and 49 ms mu-law splinters).

So evaluate what we actually want from the marks. Shift pitch by a KNOWN
amount and ask:
  f0_err    did the realized F0 move by the intended factor?     (accuracy)
  dF1..dF3  did the formants stay put? A pitch shift must NOT move the
            spectral envelope - drift here is the voice changing identity.
  dCPP      did periodicity survive? A big drop = buzzy/rough/artefacty.
  dRMS      did the energy envelope survive? (frame RMS correlation)

Detected marks are compared against UNIFORM phase-arbitrary marks on identical
audio. If epoch detection matters, it shows up here; if the two are equal,
the cheap uniform marks are all this material can support - which is itself a
decisive, actionable answer.

    /home/wags/.venvs/speechify/bin/python psola_eval.py --limit 20 --dump /home/wags/ctmp/psola_ab
"""
import argparse
import sys
from math import gcd
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config
from vdb_epochs import SR, mark_recording, uniform_marks
from voice_quality import cpp as cpp_of, formants as formants_of, track_f0

SEMITONES = (2.0, -2.0)


def load(path):
    x, sr = sf.read(str(path), dtype="float64")
    if x.ndim > 1:
        x = x.mean(axis=1)
    if sr != SR:
        g = gcd(int(sr), SR)
        x = resample_poly(x, SR // g, sr // g)
    return np.ascontiguousarray(x * (32768.0 if np.abs(x).max() <= 1.0 else 1.0))


def psola_shift(x, marks, semitones):
    """TD-PSOLA: output F0 = beta * input F0, duration preserved.

    Output marks are walked at period/beta; each takes its grain from the
    NEAREST INPUT MARK, Hann-windowed over +/- one local period. This is the
    same scheme as spfy/src/dsp/pitch_shift.c, but driven by supplied marks
    instead of autocorrelation guesses.
    """
    if len(marks) < 3:
        return x.copy()
    beta = 2.0 ** (semitones / 12.0)
    acc = np.zeros(len(x))
    wgt = np.zeros(len(x))
    periods = np.diff(marks)
    periods = np.append(periods, periods[-1])
    out_pos = float(marks[0])
    guard = 0
    while out_pos < len(x) and guard < 8 * len(x) // 20:
        guard += 1
        j = int(np.argmin(np.abs(marks - out_pos)))
        tau = int(max(4, periods[j]))
        a_in, b_in = marks[j] - tau, marks[j] + tau
        a_out, b_out = int(out_pos) - tau, int(out_pos) + tau
        if a_in < 0 or b_in >= len(x) or a_out < 0 or b_out >= len(x):
            out_pos += max(1.0, tau / beta)
            continue
        w = np.hanning(2 * tau + 1)
        acc[a_out:b_out + 1] += x[a_in:b_in + 1] * w
        wgt[a_out:b_out + 1] += w
        out_pos += max(1.0, tau / beta)
    m = wgt > 1e-6
    y = x.copy()
    y[m] = acc[m] / wgt[m]
    return np.clip(y, -32768, 32767)


def frame_rms(x, n=200, hop=80):
    return np.array([np.sqrt((x[i:i + n] ** 2).mean())
                     for i in range(0, max(1, len(x) - n), hop)])


def measure(x, y, semitones):
    """Compare shifted y against original x."""
    beta = 2.0 ** (semitones / 12.0)
    f0x, _ = track_f0(x)
    f0y, _ = track_f0(y)
    vx, vy = f0x[f0x > 0], f0y[f0y > 0]
    if len(vx) < 10 or len(vy) < 10:
        return None
    realized = np.median(vy) / np.median(vx)
    fx, fy = formants_of(x, f0x), formants_of(y, f0y)
    rx, ry = frame_rms(x), frame_rms(y)
    n = min(len(rx), len(ry))
    rcorr = (float(np.corrcoef(rx[:n], ry[:n])[0, 1]) if n > 4 else np.nan)
    return {
        "f0_err": abs(realized / beta - 1.0) * 100.0,      # % off target
        "dF1": abs(fy[0] - fx[0]), "dF2": abs(fy[1] - fx[1]),
        "dF3": abs(fy[2] - fx[2]),
        "dCPP": cpp_of(y, f0y) - cpp_of(x, f0x),
        "rms_corr": rcorr,
    }


def psola_compress(x, marks, base_hz, ratio):
    """Per-mark F0 range compression toward base_hz (the Speechify-4 tune),
    using SUPPLIED marks. Same intent as spfy_f0_retarget_block in
    spfy/src/dsp/pitch_shift.c, but marks come from pyworld's F0 rather than
    autocorrelation guesses, so this isolates 'were the marks the problem?'.

    Peak-only and asymmetric, per the user's ear-verdict that symmetric
    compression removes the phrase-final fall and sounds robotic: marks whose
    local F0 is at or below base are passed through untouched.
    """
    if len(marks) < 3:
        return x.copy()
    periods = np.diff(marks)
    periods = np.append(periods, periods[-1])
    beta = np.ones(len(marks))
    for i, p in enumerate(periods):
        f_in = SR / max(4.0, p)
        if f_in > base_hz:
            beta[i] = np.clip((f_in / base_hz) ** (ratio - 1.0), 0.5, 2.0)
    if len(beta) >= 3:                      # smooth grain-to-grain steps
        beta = np.convolve(beta, np.ones(3) / 3.0, mode="same")

    acc = np.zeros(len(x))
    wgt = np.zeros(len(x))
    out_pos = float(marks[0])
    guard = 0
    while out_pos < len(x) and guard < 8 * len(x) // 20:
        guard += 1
        j = int(np.argmin(np.abs(marks - out_pos)))
        tau = int(max(4, periods[j]))
        a_in, b_in = marks[j] - tau, marks[j] + tau
        a_out, b_out = int(out_pos) - tau, int(out_pos) + tau
        if a_in < 0 or b_in >= len(x) or a_out < 0 or b_out >= len(x):
            out_pos += max(1.0, tau / beta[j])
            continue
        w = np.hanning(2 * tau + 1)
        acc[a_out:b_out + 1] += x[a_in:b_in + 1] * w
        wgt[a_out:b_out + 1] += w
        out_pos += max(1.0, tau / beta[j])
    m = wgt > 1e-6
    y = x.copy()
    y[m] = acc[m] / wgt[m]
    return np.clip(y, -32768, 32767)


def do_flatten(args):
    """Render an ear-check set: original vs range-compressed at several
    ratios, using pyworld-driven marks."""
    out = Path(args.dump or r"/home/wags/ctmp/psola_flat2")
    out.mkdir(parents=True, exist_ok=True)
    srcs = [Path(p) for p in args.flatten.split(";") if Path(p).exists()]
    if not srcs:
        srcs = sorted(Path(args.wavdir).glob("*.wav"))[:4]
    for s in srcs:
        x = load(s)
        marks, _ = uniform_marks(x)          # F0-driven, no GCI detection
        sf.write(out / f"{s.stem}_0_original.wav",
                 (x / 32768.0).astype(np.float32), SR)
        for ratio in (0.70, 0.55, 0.40):
            y = psola_compress(x, marks, args.base, ratio)
            sf.write(out / f"{s.stem}_r{ratio:.2f}.wav",
                     (y / 32768.0).astype(np.float32), SR)
        f0o, _ = track_f0(x)
        vo = f0o[f0o > 0]
        yo = psola_compress(x, marks, args.base, 0.55)
        f0n, _ = track_f0(yo)
        vn = f0n[f0n > 0]
        span_o = np.percentile(12 * np.log2(vo / 100), 95) - \
            np.percentile(12 * np.log2(vo / 100), 5)
        span_n = np.percentile(12 * np.log2(vn / 100), 95) - \
            np.percentile(12 * np.log2(vn / 100), 5)
        print(f"{s.stem:28} span {span_o:5.1f} -> {span_n:5.1f} st (r0.55)")
    print(f"\near-check set -> {out}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--wavdir",
                    default=str(config.DATA_DIR / "psola_probe" / "s3"))
    ap.add_argument("--limit", type=int, default=20)
    ap.add_argument("--dump", help="write A/B wavs here for ear-checking")
    ap.add_argument("--flatten", nargs="?", const="",
                    help="range-compression ear-check mode; optional "
                         "';'-separated wav list")
    ap.add_argument("--base", type=float, default=120.0)
    args = ap.parse_args()
    if args.flatten is not None:
        do_flatten(args)
        return

    wavs = sorted(Path(args.wavdir).glob("*.wav"))[:args.limit]
    print(f"{len(wavs)} files from {args.wavdir}")
    dump = Path(args.dump) if args.dump else None
    if dump:
        dump.mkdir(parents=True, exist_ok=True)

    res = {("det", s): [] for s in SEMITONES}
    res.update({("uni", s): [] for s in SEMITONES})

    for w in wavs:
        x = load(w)
        if len(x) < SR // 2:
            continue
        md, _ = mark_recording(x)
        mu, _ = uniform_marks(x)
        for tag, marks in (("det", md), ("uni", mu)):
            for s in SEMITONES:
                y = psola_shift(x, marks, s)
                r = measure(x, y, s)
                if r:
                    res[(tag, s)].append(r)
                if dump and w == wavs[0]:
                    sf.write(dump / f"{w.stem}_{tag}_{s:+.0f}st.wav",
                             (y / 32768.0).astype(np.float32), SR)
        if dump and w == wavs[0]:
            sf.write(dump / f"{w.stem}_original.wav",
                     (x / 32768.0).astype(np.float32), SR)

    keys = ["f0_err", "dF1", "dF2", "dF3", "dCPP", "rms_corr"]
    print(f"\n{'arm':10} {'n':>3} " + " ".join(f"{k:>9}" for k in keys))
    for s in SEMITONES:
        for tag in ("det", "uni"):
            rows = res[(tag, s)]
            if not rows:
                continue
            med = [np.nanmedian([r[k] for r in rows]) for k in keys]
            print(f"{tag}{s:+.0f}st{'':3} {len(rows):>3} "
                  + " ".join(f"{v:9.2f}" for v in med))
    print("\nf0_err = % off the intended shift (lower better)")
    print("dF1-dF3 = formant drift in Hz (lower better; a pitch shift should")
    print("          not move formants at all)")
    print("dCPP = periodicity change in dB (less negative better)")
    print("rms_corr = energy-envelope preservation (higher better)")
    if dump:
        print(f"\near-check A/B written to {dump}")


if __name__ == "__main__":
    main()
