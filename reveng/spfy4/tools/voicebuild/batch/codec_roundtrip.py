"""Control: encode a real donna clip to codes, decode it straight back.

This isolates the codec from the model entirely. The fine-tune was trained on
`audio_codes` produced by Qwen3TTSTokenizer.encode(); if those codes do not
represent her audio, nothing downstream can, and no learning rate or epoch
count would ever fix it.

  decoded audio intelligible  -> codes are good, the fault is in the model
                                 path (my text_projection patch is then the
                                 prime suspect)
  decoded audio garbage       -> the encode step is wrong (sample rate,
                                 channel layout, scaling) and the whole
                                 training set is poison

The test can fail, which is the point. It should have been run before
training, not after.
"""
import os
import sys
import json

import torch
import soundfile as sf


def main():
    tok_path, jsonl, out_dir = sys.argv[1:4]
    n = int(sys.argv[4]) if len(sys.argv) > 4 else 2
    os.makedirs(out_dir, exist_ok=True)

    from qwen_tts import Qwen3TTSTokenizer
    tok = Qwen3TTSTokenizer.from_pretrained(tok_path, device_map="cuda:0")

    # What does the tokenizer think it wants?
    for attr in ("sampling_rate", "sample_rate", "input_sample_rate"):
        if hasattr(tok, attr):
            print(f"tokenizer.{attr} = {getattr(tok, attr)}")
        cfg = getattr(tok, "config", None)
        if cfg is not None and hasattr(cfg, attr):
            print(f"tokenizer.config.{attr} = {getattr(cfg, attr)}")

    rows = [json.loads(l) for l in open(jsonl, encoding="utf-8")][:n]
    for i, r in enumerate(rows):
        src = r["audio"]
        x, sr = sf.read(src)
        print()
        print(f"[{i}] {os.path.basename(src)}")
        print(f"    source      : {sr} Hz, {len(x) / sr:.2f}s, "
              f"peak {abs(x).max():.3f}")

        enc = tok.encode([src])
        codes = enc.audio_codes[0]
        print(f"    codes       : shape {tuple(codes.shape)}  "
              f"min {int(codes.min())} max {int(codes.max())}")
        frames = codes.shape[0]
        print(f"    implied dur : {frames / 12.0:.2f}s at 12 Hz "
              f"(source is {len(x) / sr:.2f}s)")

        # decode() wants the encode output object itself, not bare codes.
        dec = tok.decode(enc)
        print(f"    output sr   : {tok.get_output_sample_rate()}")

        import numpy as np
        wav = dec
        for _ in range(4):                       # unwrap list / tuple / dataclass
            if hasattr(wav, "audio_values"):
                wav = wav.audio_values
            elif isinstance(wav, dict):
                wav = wav.get("audio_values", wav.get("audio", wav))
            elif isinstance(wav, (list, tuple)) and len(wav):
                wav = wav[0]
            else:
                break
        if torch.is_tensor(wav):
            wav = wav.float().cpu().numpy()
        wav = np.asarray(wav).squeeze()
        out = os.path.join(out_dir, f"roundtrip_{i}.wav")
        sf.write(out, wav, tok.get_output_sample_rate())
        print(f"    wrote       : {out}  ({len(wav) / tok.get_output_sample_rate():.2f}s)")


if __name__ == "__main__":
    main()
