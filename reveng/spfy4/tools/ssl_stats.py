"""Per-layer SSL embedding statistics for a list of wavs. Runs in spfy4_asr_venv.

Layer choice is not a detail here, it is the experiment. Probing studies find
early SSL layers mirror mel/F0/formants -- i.e. the CHANNEL -- while phonetic
content peaks in the upper-middle layers, and HuBERT/WavLM hold it deeper than
wav2vec2. So there should be a layer where channel is minimised and content
maximised. `metric_bench.py` MEASURES which, instead of picking one on faith.

Emits mean + covariance per (wav, layer) so the caller can compute a Gaussian
2-Wasserstein (Frechet) distance between any pair without re-running the model
or shipping frame matrices around.

`--cmvn` additionally stores per-utterance mean/variance-normalised statistics,
so the benchmark can score "SSL layer L" and "SSL layer L + CMVN" as separate
candidate metrics and let the numbers decide whether normalisation helps.

⚠ torch lives in spfy4_asr_venv, which has no pyworld; this file therefore
imports torch and stdlib only and is driven by subprocess, exactly like
`fa_align.py`.

    /home/wags/.venvs/speechify/bin/python ssl_stats.py --wavs w.json --out s.npz
"""
import argparse
import json
import sys
import wave
from pathlib import Path

import numpy as np

SR_SSL = 16000


def load16k(path):
    import torch
    import torchaudio.functional as AF
    with wave.open(str(path), "rb") as f:
        sr, nch, sw = f.getframerate(), f.getnchannels(), f.getsampwidth()
        raw = f.readframes(f.getnframes())
    if sw != 2:
        raise RuntimeError(f"{path}: expected 16-bit PCM")
    x = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    if nch > 1:
        x = x.reshape(-1, nch).mean(1)
    t = torch.from_numpy(x.copy()).unsqueeze(0)
    if sr != SR_SSL:
        t = AF.resample(t, sr, SR_SSL)
    return t


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--wavs", required=True, help="JSON list of wav paths")
    ap.add_argument("--out", required=True)
    ap.add_argument("--layers", default="1,4,7,9,11")
    ap.add_argument("--cmvn", action="store_true", default=True)
    a = ap.parse_args()

    import torch
    import torchaudio
    torch.set_num_threads(min(24, __import__("os").cpu_count() or 8))
    bundle = torchaudio.pipelines.WAV2VEC2_ASR_BASE_960H
    model = bundle.get_model().eval()

    layers = [int(x) for x in a.layers.split(",")]
    wavs = json.loads(Path(a.wavs).read_text(encoding="utf-8"))
    out = {}
    for w in wavs:
        x = load16k(w)
        with torch.inference_mode():
            feats, _ = model.extract_features(x, num_layers=max(layers))
        key = Path(w).stem
        for li in layers:
            f = feats[li - 1][0].cpu().numpy().astype(np.float64)   # (T, D)
            if len(f) < 8:
                continue
            out[f"{key}|L{li}|mu"] = f.mean(0)
            out[f"{key}|L{li}|cov"] = np.cov(f, rowvar=False)
            if a.cmvn:
                g = (f - f.mean(0)) / (f.std(0) + 1e-8)
                out[f"{key}|L{li}c|mu"] = g.mean(0)
                out[f"{key}|L{li}c|cov"] = np.cov(g, rowvar=False)
        print(f"{key}: {len(feats)} layers", file=sys.stderr)
    np.savez_compressed(a.out, **out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
