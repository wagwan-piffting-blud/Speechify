"""Channel-robust voice comparison with ECAPA-TDNN speaker embeddings.

Every hand-built instrument today measured channel and voice together. MFCCs
separated s3-era from s4-era at 0.87, but the same model labelled our GENUINE
S3 renders "S4" 99.7% of the time -- it had learned tape cleanliness. CMVN
removed the convolutional part (0.87 -> 0.63) but not additive noise, and the
probe still failed at 94.5%.

Speaker verification embeddings are trained across thousands of hours of
mismatched recordings with channel invariance as the OBJECTIVE, not a side
effect. That makes ECAPA the right instrument for "is S4 Tom a different
voice-object from S3 Tom", provided it survives the same validation.

  GATE    embed our clean S3 renders. They must land nearer the S3-era
          centroid than the S4-era one. Everything else has failed this.
          If ECAPA fails it, the embeddings are not invariant on concatenative
          TTS through a transmitter, and the era number below means nothing.
  SCORE   only if the gate passes: s3-era vs s4-era separability, with a
          shuffled-label null and grouped CV by source recording.

  python era_ecapa.py [--limit N]
"""
from __future__ import annotations

import argparse
import sys
import wave
from pathlib import Path

import numpy as np
import torch
from sklearn.ensemble import RandomForestClassifier
from sklearn.model_selection import GroupKFold, cross_val_score
from speechbrain.inference.speaker import EncoderClassifier
from speechbrain.utils.fetching import LocalStrategy
from tqdm import tqdm

T = Path(__file__).resolve().parent
sys.path.insert(0, str(T))
from era_diff import build_pairs   # noqa: E402

CLIPS = Path(r"/home/wags/ctmp/era_diff/clips")
MODEL_DIR = r"/home/wags/ctmp/ecapa_model"
EMB_CACHE = Path(r"/home/wags/ctmp/era_diff/ecapa_emb.npz")
SR_IN, SR_MODEL = 8000, 16000


def read_wav(p):
    with wave.open(str(p), "rb") as w:
        sr = w.getframerate()
        x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    return x.astype(np.float32) / 32768.0, sr


def to_16k(x, sr):
    """ECAPA expects 16 kHz. Our clips are 8 kHz; linear upsample is fine --
    it adds no content, and crucially it is applied IDENTICALLY to all three
    conditions so it cannot bias the comparison."""
    if sr == SR_MODEL:
        return x
    n = int(round(len(x) * SR_MODEL / sr))
    return np.interp(np.linspace(0, len(x) - 1, n),
                     np.arange(len(x)), x).astype(np.float32)


def cos(a, b):
    return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-12))


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--refresh", action="store_true")
    args = ap.parse_args()

    pairs = build_pairs(args.limit)
    idx = [n for n in range(len(pairs))
           if all((CLIPS / f"{n:04d}_{s}.wav").exists()
                  for s in ("ours", "early", "late"))]
    print(f"complete triples: {len(idx)}")

    if EMB_CACHE.exists() and not args.refresh:
        z = np.load(EMB_CACHE, allow_pickle=True)
        E = {k: z[k] for k in ("ours", "early", "late")}
        keep = list(z["idx"])
        groups = z["groups"]
    else:
        enc = EncoderClassifier.from_hparams(
            source="speechbrain/spkrec-ecapa-voxceleb", savedir=MODEL_DIR,
            local_strategy=LocalStrategy.COPY)
        E = {"ours": [], "early": [], "late": []}
        keep, groups = [], []
        for n in tqdm(idx, desc="embed"):
            try:
                vecs = {}
                for side in ("ours", "early", "late"):
                    x, sr = read_wav(CLIPS / f"{n:04d}_{side}.wav")
                    if x.size < int(0.4 * sr):
                        raise ValueError("too short")
                    w = torch.from_numpy(to_16k(x, sr)).unsqueeze(0)
                    with torch.no_grad():
                        vecs[side] = enc.encode_batch(w).squeeze().numpy()
            except Exception:
                continue
            for side in E:
                E[side].append(vecs[side])
            keep.append(n)
            groups.append(pairs[n]["early"][5])
        E = {k: np.array(v) for k, v in E.items()}
        groups = np.array(groups)
        np.savez(EMB_CACHE, idx=np.array(keep), groups=groups, **E)

    print(f"embedded triples: {len(keep)}\n")

    c3 = E["early"].mean(0)
    c4 = E["late"].mean(0)
    print("=== GATE: where do our CLEAN S3 renders sit? ===")
    d3 = np.array([cos(v, c3) for v in E["ours"]])
    d4 = np.array([cos(v, c4) for v in E["ours"]])
    near3 = 100.0 * float(np.mean(d3 > d4))
    print(f"  cosine to S3-era centroid : {d3.mean():.4f}")
    print(f"  cosine to S4-era centroid : {d4.mean():.4f}")
    print(f"  our renders nearer S3     : {near3:.1f}%   "
          f"(nearer S4: {100-near3:.1f}%)")

    # sanity: how far apart are the two era centroids at all?
    print(f"\n  cos(S3 centroid, S4 centroid) = {cos(c3, c4):.4f}")
    within3 = np.array([cos(v, c3) for v in E["early"]]).mean()
    within4 = np.array([cos(v, c4) for v in E["late"]]).mean()
    print(f"  mean within-era cohesion: S3 {within3:.4f}   S4 {within4:.4f}")

    gate_ok = near3 >= 50.0
    print(f"\n  GATE {'PASSED' if gate_ok else 'FAILED'} -- "
          + ("embeddings place our S3 engine with S3-era broadcasts, so they "
             "are ignoring the channel."
             if gate_ok else
             "embeddings still track the recording, not the voice; the era "
             "score below is NOT an engine measurement."))

    print("\n=== SCORE: s3-era vs s4-era separability (grouped CV) ===")
    X = np.vstack([E["early"], E["late"]])
    y = np.r_[np.zeros(len(E["early"])), np.ones(len(E["late"]))]
    g = np.r_[groups, groups]
    rf = RandomForestClassifier(n_estimators=400, random_state=0, n_jobs=-1)
    sc = cross_val_score(rf, X, y, groups=g, cv=GroupKFold(n_splits=5),
                         scoring="accuracy")
    rng = np.random.default_rng(0)
    ysh = rng.permutation(y)
    scn = cross_val_score(rf, X, ysh, groups=g, cv=GroupKFold(n_splits=5),
                          scoring="accuracy")
    print(f"  ECAPA embeddings   {sc.mean():.3f} +- {sc.std():.3f}")
    print(f"  shuffled null      {scn.mean():.3f} +- {scn.std():.3f}")
    if not gate_ok:
        print("\n  (reported for completeness only -- the gate failed.)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
