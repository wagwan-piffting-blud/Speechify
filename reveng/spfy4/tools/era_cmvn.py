"""Remove the channel instead of simulating it: CMVN, then re-test.

channel_validate.py tried to SYNTHESISE the broadcast chain onto our clean
renders and failed outright -- ours-vs-s3 stayed at 0.999 after processing.
This does the inverse, which is the standard treatment: a linear convolutional
channel (transmitter EQ, tape response, codec colouration) is an ADDITIVE
CONSTANT in the cepstral domain, so subtracting each recording's own cepstral
mean cancels it exactly. Variance normalisation additionally flattens gain and
dynamics differences.

The experiment is validation-first, as it should have been all along:

  PROBE   train on off-air s3-vs-s4, predict our CLEAN renders (true = S3).
          Raw features called them S4 97.5% of the time -- the model had
          learned cleanliness. If CMVN removes the channel, the probe should
          swing toward S3.
  SCORE   only if the probe behaves, the s3-vs-s4 accuracy means something
          about ENGINES rather than about tape.

Reported for raw / CMN / CMVN side by side so the effect of each step is
visible rather than asserted.

  python era_cmvn.py [--limit N]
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
from era_diff import build_pairs                 # noqa: E402
from era_classify import CLIPS, FB, DCT, NFFT, HOP, WIN_DB   # noqa: E402


def read_wav(p):
    with wave.open(str(p), "rb") as w:
        x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    return x.astype(np.float64) / 32768.0


def cepstra(path):
    """Per-frame cepstra over speech-active frames, (ncep, T)."""
    x = read_wav(path)
    if x.size < NFFT * 2:
        return None
    fr = np.array([x[i:i + NFFT] * np.hanning(NFFT)
                   for i in range(0, len(x) - NFFT, HOP)])
    if fr.shape[0] < 6:
        return None
    e = 20 * np.log10(np.sqrt((fr ** 2).mean(axis=1)) + 1e-12)
    act = e > (e.max() + WIN_DB)
    if act.sum() < 6:
        act = np.ones(len(e), bool)
    pw_ = np.abs(np.fft.rfft(fr[act], axis=1)) ** 2
    return DCT @ np.log(FB @ pw_.T + 1e-10)


def featurise(cep, mode):
    """mode: raw | cmn | cmvn -> fixed-length vector."""
    c = cep.copy()
    if mode in ("cmn", "cmvn"):
        c = c - c.mean(axis=1, keepdims=True)
    if mode == "cmvn":
        c = c / (c.std(axis=1, keepdims=True) + 1e-8)
    d = np.diff(c, axis=1) if c.shape[1] > 1 else np.zeros_like(c)
    return np.concatenate([c.mean(1), c.std(1), np.abs(d).mean(1)])


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    pairs = build_pairs(args.limit)
    cache = {}
    for n, pr in enumerate(tqdm(pairs, desc="cepstra")):
        for side in ("early", "late", "ours"):
            p = CLIPS / f"{n:04d}_{side}.wav"
            if not p.exists():
                continue
            c = cepstra(p)
            if c is not None and np.all(np.isfinite(c)):
                cache[(n, side)] = (c, pr[side][5] if side != "ours" else None)

    print()
    for mode in ("raw", "cmn", "cmvn"):
        X, y, g, O = [], [], [], []
        for (n, side), (c, src) in cache.items():
            v = featurise(c, mode)
            if not np.all(np.isfinite(v)):
                continue
            if side == "ours":
                O.append(v)
            else:
                X.append(v)
                y.append(0 if side == "early" else 1)
                g.append(src)
        X, y, g, O = np.array(X), np.array(y), np.array(g), np.array(O)
        if len(set(y)) < 2 or O.size == 0:
            continue

        rf = RandomForestClassifier(n_estimators=300, random_state=0, n_jobs=-1)
        sc = cross_val_score(rf, X, y, groups=g, cv=GroupKFold(n_splits=5),
                             scoring="accuracy")
        rf.fit(X, y)
        pred = rf.predict(O)
        pct_s3 = 100.0 * float(np.mean(pred == 0))
        pS4 = float(rf.predict_proba(O)[:, 1].mean())
        print(f"{mode.upper():>5}  s3-vs-s4 CV {sc.mean():.3f}+-{sc.std():.3f}"
              f"   |  PROBE: our S3 renders -> S3 {pct_s3:5.1f}% "
              f"/ S4 {100-pct_s3:5.1f}%  (mean P(S4)={pS4:.3f})")

    print("\nreading it:")
    print("  probe near 100% S4  -> model is keying on cleanliness; the "
          "s3-vs-s4 number is channel, not engine.")
    print("  probe swings to S3  -> channel largely removed; the s3-vs-s4 "
          "number is then about the engines.")
    print("  probe near 50%      -> our renders are simply out of "
          "distribution; inconclusive either way.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
