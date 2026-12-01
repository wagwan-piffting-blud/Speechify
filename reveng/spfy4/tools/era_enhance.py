"""Strip the broadcast chain with neural enhancement, then re-test.

Reproducing a chain is easy (Audacity + VSTs). Removing one is the hard
direction, and it is the only direction we have not tried. channel_validate.py
tried to ADD the chain to our clean renders and failed at 0.999; CMVN removed
the convolutional part only; ECAPA was more channel-robust than anything else
but still failed its gate at 84.3%.

Design point that is easy to get wrong: the enhancer imposes its OWN signature
on whatever it touches. Enhancing only the broadcasts would make "was it
enhanced" the most learnable feature in the data. So ALL THREE conditions go
through the identical model, including our already-clean renders.

  GATE   enhanced-ours must land nearer enhanced-S3 than enhanced-S4.
         Same engine, both now chain-stripped. Everything so far has failed
         this: raw MFCC 99.7% wrong, CMVN 94.5%, ECAPA 84.3%.
  SCORE  only on passing: enhanced-S3 vs enhanced-S4 separability.

  python era_enhance.py [--limit N] [--model metricgan|mimic]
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
from speechbrain.inference.enhancement import SpectralMaskEnhancement
from speechbrain.inference.speaker import EncoderClassifier
from speechbrain.utils.fetching import LocalStrategy
from speechbrain.utils.importutils import LazyModule
from tqdm import tqdm


def defuse_lazy_modules():
    """MetricGAN+'s hyperparams.yaml references the deprecated
    `speechbrain.pretrained`. Emitting that deprecation warning makes
    `inspect` walk sys.modules calling hasattr(mod, '__file__'), which fires
    LazyModule.__getattr__ and tries to import optional extras that are not
    installed on Windows (k2, wordemb) -- turning a warning into a fatal
    ImportError. Giving each lazy module a real __file__ stops __getattr__
    being reached at all, without importing anything."""
    n = 0
    for mod in list(sys.modules.values()):
        if isinstance(mod, LazyModule) and "__file__" not in mod.__dict__:
            mod.__dict__["__file__"] = "<lazy>"
            n += 1
    return n

T = Path(__file__).resolve().parent
sys.path.insert(0, str(T))
from era_diff import build_pairs   # noqa: E402

CLIPS = Path(r"/home/wags/ctmp/era_diff/clips")
ENH = Path(r"/home/wags/ctmp/era_diff/enhanced")
SR_IN, SR_MODEL = 8000, 16000
MODELS = {
    "metricgan": "speechbrain/metricgan-plus-voicebank",
    "mimic": "speechbrain/mtl-mimic-voicebank",
}


def read_wav(p):
    with wave.open(str(p), "rb") as w:
        sr = w.getframerate()
        x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    return x.astype(np.float32) / 32768.0, sr


def write_wav(p, x, sr):
    x = np.clip(x, -1.0, 1.0)
    with wave.open(str(p), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((x * 32767.0).astype("<i2").tobytes())


def resample(x, sr_from, sr_to):
    if sr_from == sr_to:
        return x
    n = int(round(len(x) * sr_to / sr_from))
    return np.interp(np.linspace(0, len(x) - 1, n),
                     np.arange(len(x)), x).astype(np.float32)


def cos(a, b):
    return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-12))


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--model", default="metricgan", choices=list(MODELS))
    args = ap.parse_args()
    ENH.mkdir(parents=True, exist_ok=True)

    pairs = build_pairs(args.limit)
    idx = [n for n in range(len(pairs))
           if all((CLIPS / f"{n:04d}_{s}.wav").exists()
                  for s in ("ours", "early", "late"))]
    print(f"complete triples: {len(idx)}   model: {MODELS[args.model]}")

    defuse_lazy_modules()
    enh = SpectralMaskEnhancement.from_hparams(
        source=MODELS[args.model],
        savedir=rf"/home/wags/ctmp/enh_{args.model}",
        local_strategy=LocalStrategy.COPY)

    print("enhancing all three conditions identically ...")
    for n in tqdm(idx, desc="enhance"):
        for side in ("ours", "early", "late"):
            dst = ENH / f"{n:04d}_{side}.wav"
            if dst.exists():
                continue
            x, sr = read_wav(CLIPS / f"{n:04d}_{side}.wav")
            if x.size < int(0.3 * sr):
                continue
            w16 = torch.from_numpy(resample(x, sr, SR_MODEL)).unsqueeze(0)
            with torch.no_grad():
                y = enh.enhance_batch(w16, lengths=torch.tensor([1.0]))
            y = y.squeeze().cpu().numpy()
            # back to 8 kHz: our engine cannot exceed that band, so the
            # comparison must not hand the broadcasts extra bandwidth
            write_wav(dst, resample(y, SR_MODEL, SR_IN), SR_IN)

    print("embedding enhanced audio with ECAPA ...")
    spk = EncoderClassifier.from_hparams(
        source="speechbrain/spkrec-ecapa-voxceleb",
        savedir=r"/home/wags/ctmp/ecapa_model", local_strategy=LocalStrategy.COPY)
    E = {"ours": [], "early": [], "late": []}
    groups = []
    for n in tqdm(idx, desc="embed"):
        try:
            v = {}
            for side in ("ours", "early", "late"):
                p = ENH / f"{n:04d}_{side}.wav"
                if not p.exists():
                    raise FileNotFoundError
                x, sr = read_wav(p)
                w = torch.from_numpy(resample(x, sr, SR_MODEL)).unsqueeze(0)
                with torch.no_grad():
                    v[side] = spk.encode_batch(w).squeeze().numpy()
        except Exception:
            continue
        for s in E:
            E[s].append(v[s])
        groups.append(pairs[n]["early"][5])
    E = {k: np.array(v) for k, v in E.items()}
    groups = np.array(groups)
    print(f"embedded triples: {len(groups)}\n")
    if len(groups) < 20:
        print("too few triples")
        return 1

    c3, c4 = E["early"].mean(0), E["late"].mean(0)
    d3 = np.array([cos(v, c3) for v in E["ours"]])
    d4 = np.array([cos(v, c4) for v in E["ours"]])
    near3 = 100.0 * float(np.mean(d3 > d4))
    print("=== GATE (after enhancement) ===")
    print(f"  cos(ours, S3 centroid) {d3.mean():.4f}   "
          f"cos(ours, S4 centroid) {d4.mean():.4f}")
    print(f"  our renders nearer S3: {near3:.1f}%  "
          f"(nearer S4: {100-near3:.1f}%)")
    print(f"  cos(S3 centroid, S4 centroid) = {cos(c3, c4):.4f}")
    print(f"  within-era cohesion: S3 "
          f"{np.mean([cos(v, c3) for v in E['early']]):.4f}  "
          f"S4 {np.mean([cos(v, c4) for v in E['late']]):.4f}")
    ok = near3 >= 50.0
    print(f"\n  GATE {'PASSED' if ok else 'FAILED'}")
    print("  reference: raw MFCC 0.3% nearer S3, CMVN 5.5%, ECAPA 15.7%")

    X = np.vstack([E["early"], E["late"]])
    y = np.r_[np.zeros(len(E["early"])), np.ones(len(E["late"]))]
    g = np.r_[groups, groups]
    rf = RandomForestClassifier(n_estimators=400, random_state=0, n_jobs=-1)
    sc = cross_val_score(rf, X, y, groups=g, cv=GroupKFold(n_splits=5),
                         scoring="accuracy")
    rng = np.random.default_rng(0)
    scn = cross_val_score(rf, X, rng.permutation(y), groups=g,
                          cv=GroupKFold(n_splits=5), scoring="accuracy")
    print(f"\n=== SCORE: enhanced S3 vs S4 ===")
    print(f"  accuracy {sc.mean():.3f} +- {sc.std():.3f}   "
          f"null {scn.mean():.3f}")
    if not ok:
        print("  (gate failed -- not an engine measurement)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
