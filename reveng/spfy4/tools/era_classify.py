"""Is the S3-vs-S4 difference measurable at all? Ask a classifier.

era_diff.py compared GLOBAL DISTRIBUTIONAL statistics (median, IQR, mean
jitter, average tilt) and found the engine delta weak. But those statistics
are mathematically invariant to structure: two renders can share a median and
a spread while placing the accent on different words. We saw exactly that on
the radar phrase -- ours peaked at 10% of the phrase, S4 at 49%, with similar
medians. The ear catches that instantly; a median cannot see it.

So "weak in the summary statistics I chose" is not "the engines are alike".
If a community can pick S4 out of a lineup, a classifier should too. This
tests that, and -- more usefully -- ablates feature families to say WHERE the
difference lives.

Design notes that matter:

* GROUPED cross-validation by source recording. Many clips come from the same
  mp3, so a random split lets the model memorise one tape's channel signature
  and score high for the wrong reason.
* Feature families are scored separately. Spectral features carry BOTH timbre
  and channel; prosody/timing features are far less channel-sensitive. If
  prosody alone separates the eras, that is an engine difference. If only
  spectral does, it is probably the broadcast chain.
* A label-shuffled null runs alongside; grouped CV on correlated data can
  score above 0.5 by itself, so the null is the real baseline, not 50%.

  python era_classify.py [--limit N]
"""
from __future__ import annotations

import argparse
import sys
import wave
from pathlib import Path

import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import GroupKFold, cross_val_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from tqdm import tqdm

sys.path.insert(0, str(Path(__file__).resolve().parent))
from era_diff import build_pairs, measure   # noqa: E402

WORK = Path(r"/home/wags/ctmp/era_diff")
CLIPS = WORK / "clips"
SR = 8000
NFFT, HOP, NMEL, NCEP = 512, 128, 26, 13
WIN_DB = -34.0


def mel_fb(sr=SR, nfft=NFFT, nmel=NMEL):
    def hz2mel(f):
        return 2595.0 * np.log10(1.0 + f / 700.0)

    def mel2hz(m):
        return 700.0 * (10 ** (m / 2595.0) - 1.0)
    lo, hi = hz2mel(50.0), hz2mel(sr / 2.0)
    pts = mel2hz(np.linspace(lo, hi, nmel + 2))
    bins = np.floor((nfft + 1) * pts / sr).astype(int)
    fb = np.zeros((nmel, nfft // 2 + 1))
    for i in range(nmel):
        a, b, c = bins[i], bins[i + 1], bins[i + 2]
        if b == a:
            b = a + 1
        if c == b:
            c = b + 1
        if c >= fb.shape[1]:
            c = fb.shape[1] - 1
        if b >= c or a >= b:
            continue
        fb[i, a:b] = np.linspace(0, 1, b - a)
        fb[i, b:c] = np.linspace(1, 0, c - b)
    return fb


FB = mel_fb()
DCT = np.cos(np.pi / NMEL * (np.arange(NMEL) + 0.5)[None, :]
             * np.arange(NCEP)[:, None])


def read_wav(p):
    with wave.open(str(p), "rb") as w:
        sr = w.getframerate()
        x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    return x.astype(np.float64) / 32768.0, sr


def spectral_feats(path):
    x, sr = read_wav(path)
    if x.size < NFFT * 2:
        return None
    fr = np.array([x[i:i + NFFT] * np.hanning(NFFT)
                   for i in range(0, len(x) - NFFT, HOP)])
    if fr.shape[0] < 4:
        return None
    pw_ = np.abs(np.fft.rfft(fr, axis=1)) ** 2
    e = 20 * np.log10(np.sqrt((fr ** 2).mean(axis=1)) + 1e-12)
    act = e > (e.max() + WIN_DB)
    if act.sum() < 4:
        act = np.ones(len(e), bool)
    mel = np.log(FB @ pw_[act].T + 1e-10)          # (nmel, T)
    cep = DCT @ mel                                 # (ncep, T)
    d = np.diff(cep, axis=1) if cep.shape[1] > 1 else np.zeros_like(cep)
    return np.concatenate([cep.mean(1), cep.std(1), np.abs(d).mean(1)])


PROS_KEYS = ["span", "med", "iqr", "p5", "p95", "acc", "jit", "decl", "voiced"]


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    pairs = build_pairs(args.limit)
    X_spec, X_pros, y, groups = [], [], [], []
    for n, pr in enumerate(tqdm(pairs, desc="features")):
        for side, lab in (("early", 0), ("late", 1)):
            p = CLIPS / f"{n:04d}_{side}.wav"
            if not p.exists():
                continue
            s = spectral_feats(p)
            m = measure(p)
            if s is None or m is None:
                continue
            pros = [m[k] for k in PROS_KEYS]
            if not np.all(np.isfinite(s)) or not np.all(np.isfinite(pros)):
                continue
            X_spec.append(s)
            X_pros.append(pros)
            y.append(lab)
            groups.append(pr[side][5])          # source mp3 -> CV group

    X_spec = np.array(X_spec)
    X_pros = np.array(X_pros)
    y = np.array(y)
    groups = np.array(groups)
    print(f"\nclips: {len(y)}  (s3={np.sum(y==0)}, s4={np.sum(y==1)})  "
          f"distinct source recordings: {len(set(groups))}")

    n_splits = min(5, len(set(groups)))
    cv = GroupKFold(n_splits=n_splits)

    def run(name, X, shuffle=False):
        yy = y.copy()
        if shuffle:
            rng = np.random.default_rng(0)
            yy = rng.permutation(yy)
        clf = make_pipeline(StandardScaler(),
                            LogisticRegression(max_iter=2000, C=1.0))
        a = cross_val_score(clf, X, yy, groups=groups, cv=cv,
                            scoring="accuracy")
        rf = RandomForestClassifier(n_estimators=300, random_state=0,
                                    n_jobs=-1)
        b = cross_val_score(rf, X, yy, groups=groups, cv=cv,
                            scoring="accuracy")
        print(f"  {name:34s} logreg {a.mean():.3f}+-{a.std():.3f}   "
              f"forest {b.mean():.3f}+-{b.std():.3f}")
        return b.mean()

    print("\ngrouped CV by source recording (a model cannot memorise one tape)")
    print("-" * 78)
    run("spectral (MFCC) only", X_spec)
    run("prosody/timing only", X_pros)
    run("both", np.hstack([X_spec, X_pros]))
    print("  --- null (labels shuffled) ---")
    run("both, SHUFFLED labels", np.hstack([X_spec, X_pros]), shuffle=True)

    rf = RandomForestClassifier(n_estimators=400, random_state=0, n_jobs=-1)
    rf.fit(X_pros, y)
    imp = sorted(zip(PROS_KEYS, rf.feature_importances_),
                 key=lambda t: -t[1])
    print("\nprosody feature importance (whole set):")
    for k, v in imp:
        print(f"    {k:>8}: {v:.3f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
