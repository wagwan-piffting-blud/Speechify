"""Estimate the broadcast chain per era, apply it to clean renders, VALIDATE.

Distinct from channel_match.py (2026-06-18), which derives an spfy->v4 EQ for
LISTENING. This one exists to test a CLASSIFIER confound.

The confound: every S4 reference went through a transmitter and our renders are
studio-clean. A classifier trained on off-air s3-vs-s4 reaches 0.88, but labels
our genuine S3 renders "S4" 97.5% of the time -- it learned CLEANLINESS, not
engine identity. So 0.88 measures 2005-tape vs 2015-tape, not S3 vs S4.

  STEP 1  pooled channel profile per era: speech LTAS, noise LTAS, and the
          speech-to-noise level gap.
  STEP 2  VALIDATION -- degrade ours with the S3-era channel and classify
          against real s3_offair. Same engine, same chain => must fall to
          CHANCE. Undegraded ours-vs-s3 is the baseline it has to fall from.
  STEP 3  only if step 2 passes: degrade ours with the S4-era channel and
          classify against s4_offair. Above chance = a real engine delta.

Step 3 without step 2 is worthless: if the validation does not collapse, any
step-3 number is leftover channel, not engine.

  python channel_validate.py [--limit N] [--step3]
"""
from __future__ import annotations

import argparse
import sys
import wave
from pathlib import Path

import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.model_selection import GroupKFold, cross_val_score
from tqdm import tqdm

T = Path(__file__).resolve().parent
sys.path.insert(0, str(T))
from era_diff import build_pairs                # noqa: E402
from era_classify import spectral_feats, CLIPS  # noqa: E402

SR = 8000
NFFT, HOP = 512, 128
OUTDIR = Path(r"/home/wags/ctmp/era_diff/degraded")


def read_wav(p):
    with wave.open(str(p), "rb") as w:
        x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    return x.astype(np.float64) / 32768.0


def write_wav(p, x):
    x = np.clip(x, -1.0, 1.0)
    with wave.open(str(p), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((x * 32767.0).astype("<i2").tobytes())


def frames(x):
    if x.size < NFFT:
        return np.zeros((0, NFFT))
    return np.array([x[i:i + NFFT] * np.hanning(NFFT)
                     for i in range(0, len(x) - NFFT, HOP)])


def smooth(v, k=5):
    return np.convolve(np.pad(v, k // 2, mode="edge"),
                       np.ones(k) / k, mode="valid")


def profile(paths, desc):
    sp, nz, gaps = [], [], []
    for p in tqdm(paths, desc=desc):
        f = frames(read_wav(p))
        if f.shape[0] < 8:
            continue
        mag = np.abs(np.fft.rfft(f, axis=1))
        e = 20 * np.log10(np.sqrt((f ** 2).mean(axis=1)) + 1e-12)
        hi, lo = e >= np.percentile(e, 75), e <= np.percentile(e, 15)
        if hi.sum() < 2 or lo.sum() < 2:
            continue
        sp.append(mag[hi].mean(axis=0))
        nz.append(mag[lo].mean(axis=0))
        gaps.append(float(np.percentile(e, 75) - np.percentile(e, 15)))
    if not sp:
        raise SystemExit(f"no usable audio for {desc}")
    return dict(speech=smooth(20 * np.log10(np.mean(sp, axis=0) + 1e-12)),
                noise=smooth(20 * np.log10(np.mean(nz, axis=0) + 1e-12)),
                gap=float(np.median(gaps)))


def degrade(x, src, tgt, rng):
    f = frames(x)
    if f.shape[0] < 2:
        return x
    g = 10 ** (np.clip(tgt["speech"] - src["speech"], -25.0, 25.0) / 20.0)
    rec = np.fft.irfft(np.fft.rfft(f, axis=1) * g[None, :], n=NFFT, axis=1)
    out = np.zeros(len(x) + NFFT)
    wsum = np.zeros(len(x) + NFFT)
    win = np.hanning(NFFT)
    for i in range(rec.shape[0]):
        a = i * HOP
        out[a:a + NFFT] += rec[i]
        wsum[a:a + NFFT] += win ** 2
    out = out[:len(x)] / np.maximum(wsum[:len(x)], 1e-6)

    rms = np.sqrt((out ** 2).mean()) + 1e-12
    nspec = 10 ** (tgt["noise"] / 20.0)
    nfr = rng.normal(size=(max(2, len(out) // HOP + 2), NFFT))
    nrec = np.fft.irfft(np.fft.rfft(nfr, axis=1) * nspec[None, :],
                        n=NFFT, axis=1)
    noise = np.zeros(len(out) + NFFT)
    for i in range(nrec.shape[0]):
        a = i * HOP
        if a + NFFT <= len(noise):
            noise[a:a + NFFT] += nrec[i] * win
    noise = noise[:len(out)]
    noise *= (rms * 10 ** (-tgt["gap"] / 20.0)) / (np.sqrt((noise ** 2).mean()) + 1e-12)
    y = out + noise
    pk = np.abs(y).max()
    return y * (0.99 / pk) if pk > 0.99 else y


def classify(pa, pb, groups, label):
    X, y, g = [], [], []
    for p, lab, gr in ([(p, 0, gg) for p, gg in zip(pa, groups)] +
                       [(p, 1, gg) for p, gg in zip(pb, groups)]):
        s = spectral_feats(p)
        if s is None or not np.all(np.isfinite(s)):
            continue
        X.append(s)
        y.append(lab)
        g.append(gr)
    X, y, g = np.array(X), np.array(y), np.array(g)
    if len(set(y)) < 2:
        print(f"  {label}: insufficient data")
        return None
    rf = RandomForestClassifier(n_estimators=300, random_state=0, n_jobs=-1)
    sc = cross_val_score(rf, X, y, groups=g, cv=GroupKFold(n_splits=5),
                         scoring="accuracy")
    print(f"  {label:46s} {sc.mean():.3f} +- {sc.std():.3f}  (n={len(y)})")
    return float(sc.mean())


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--step3", action="store_true")
    args = ap.parse_args()
    OUTDIR.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(0)

    pairs = build_pairs(args.limit)
    idx = [n for n in range(len(pairs))
           if all((CLIPS / f"{n:04d}_{s}.wav").exists()
                  for s in ("ours", "early", "late"))]
    print(f"complete triples: {len(idx)}")
    ours = [CLIPS / f"{n:04d}_ours.wav" for n in idx]
    s3 = [CLIPS / f"{n:04d}_early.wav" for n in idx]
    s4 = [CLIPS / f"{n:04d}_late.wav" for n in idx]

    print("\nSTEP 1 - channel profiles")
    p_ours, p_s3, p_s4 = (profile(ours, "ours "), profile(s3, "s3   "),
                          profile(s4, "s4   "))
    fq = np.fft.rfftfreq(NFFT, 1.0 / SR)
    band = (fq >= 300) & (fq <= 3500)
    for nm, pr in (("ours", p_ours), ("s3", p_s3), ("s4", p_s4)):
        tilt = np.polyfit(fq[band] / 1000.0, pr["speech"][band], 1)[0]
        print(f"    {nm:5s} tilt {tilt:+6.2f} dB/kHz   gap {pr['gap']:5.1f} dB")

    print("\nSTEP 2 - VALIDATION (degrade ours with the S3-era chain)")
    deg3 = []
    for n, p in zip(idx, tqdm(ours, desc="degrade")):
        d = OUTDIR / f"{n:04d}_ours_s3ch.wav"
        if not d.exists():
            write_wav(d, degrade(read_wav(p), p_ours, p_s3, rng))
        deg3.append(d)

    groups = np.array(idx)
    print()
    base = classify(ours, s3, groups, "ours RAW      vs s3_offair  (baseline)")
    val = classify(deg3, s3, groups, "ours S3-CHAIN vs s3_offair  (VALIDATION)")
    if base is not None and val is not None:
        print(f"\n  {base:.3f} -> {val:.3f}  ({val - base:+.3f})")
        if val < 0.62:
            print("  => channel model ACCEPTED. Step 3 would be meaningful.")
        else:
            print("  => channel model INCOMPLETE -- the chain is still "
                  "separable, so step 3 would measure leftover channel, "
                  "not the engine. Do not trust it yet.")

    if args.step3:
        print("\nSTEP 3 - ours with the S4-era chain vs s4_offair")
        deg4 = []
        for n, p in zip(idx, tqdm(ours, desc="degrade")):
            d = OUTDIR / f"{n:04d}_ours_s4ch.wav"
            if not d.exists():
                write_wav(d, degrade(read_wav(p), p_ours, p_s4, rng))
            deg4.append(d)
        classify(deg4, s4, groups, "ours S4-CHAIN vs s4_offair  (ENGINE test)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
