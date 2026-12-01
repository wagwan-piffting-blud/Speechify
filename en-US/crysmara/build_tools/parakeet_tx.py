"""Transcribe corpus WAVs with Parakeet TDT 0.6b v2 (onnx-asr) and set them beside the existing Whisper .txt.
Writes OUT.json {stem: {"parakeet": text, "whisper": text}}.
  python parakeet_tx.py CORPUS_DIR OUT.json [--limit N] [--model nemo-parakeet-tdt-0.6b-v2]"""
import json
import sys
import time
from pathlib import Path

import numpy as np
import onnx_asr
import soundfile as sf


def main():
    corpus, out = Path(sys.argv[1]), Path(sys.argv[2])
    limit = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else 0
    model = sys.argv[sys.argv.index("--model") + 1] if "--model" in sys.argv else "nemo-parakeet-tdt-0.6b-v2"
    t0 = time.time()
    asr = onnx_asr.load_model(model)
    print(f"model loaded in {time.time() - t0:.1f}s", flush=True)
    wavs = sorted(corpus.glob("crys_*.wav"))
    if limit:
        wavs = wavs[::max(1, len(wavs) // limit)][:limit]
    res, t0, secs = {}, time.time(), 0.0
    for k, w in enumerate(wavs):
        x, sr = sf.read(str(w), dtype="float32")
        secs += len(x) / sr
        text = asr.recognize(x, sample_rate=sr)
        res[w.stem] = {"parakeet": text, "whisper": w.with_suffix(".txt").read_text(encoding="utf-8").strip()}
        if k % 100 == 0:
            el = time.time() - t0
            print(f"  {k}/{len(wavs)}  {secs / max(el, 1e-3):.0f}x realtime", flush=True)
    out.write_text(json.dumps(res, indent=1), encoding="utf-8")
    el = time.time() - t0
    print(f"{len(res)} files, {secs:.0f} s audio in {el:.1f} s ({secs / max(el, 1e-3):.0f}x realtime) -> {out}")


if __name__ == "__main__":
    main()
