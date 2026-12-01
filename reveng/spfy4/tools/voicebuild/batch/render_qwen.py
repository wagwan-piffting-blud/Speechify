"""Render text through a fine-tuned Qwen3-TTS checkpoint.

Renders the SAME sentences from every checkpoint given, so epochs can be
compared by ear on identical text rather than on a loss curve -- TTS models
overfit training prosody long before the loss says so.

Two text sets are rendered:
  demo     the tornado-warning sentence every other arm has used
  heldout  lines from data/heldout.jsonl, which were removed from training,
           so what comes back is generation and not recitation
"""
import os
import sys
import json
import time
import argparse

import torch
import soundfile as sf

DEMO = [
    ("demo_tornado",
     "The National Weather Service in Melbourne has issued a tornado warning "
     "for northern Lake County in east central Florida."),
    ("demo_obs",
     "The nine a.m. area weather observations. At Salisbury, sunny. "
     "Temperature fifty one, dew point thirty four."),
    ("demo_general",
     "It became a quiet leisure for the crews who had worked all night."),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--checkpoints", nargs="+", required=True)
    ap.add_argument("--speaker", default="donna")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--heldout", default="/home/wags/ctmp/qwen/data/heldout.jsonl")
    ap.add_argument("--n-heldout", type=int, default=2)
    # The library default is 4096 codec tokens = 341 s of audio at 12 Hz. A
    # checkpoint that has lost its stop token runs to that cap on EVERY
    # utterance, which reads as a hang rather than as a failure. Capping it
    # low makes the failure fast and visible: an output that lands exactly on
    # cap/12 seconds did not stop on its own.
    ap.add_argument("--max-new-tokens", type=int, default=512)
    a = ap.parse_args()

    from qwen_tts import Qwen3TTSModel

    jobs = list(DEMO)
    if os.path.exists(a.heldout):
        with open(a.heldout, encoding="utf-8") as f:
            for i, line in enumerate(f):
                if i >= a.n_heldout:
                    break
                jobs.append((f"heldout_{i + 1}", json.loads(line)["text"]))

    os.makedirs(a.out_dir, exist_ok=True)
    print(f"{len(jobs)} texts x {len(a.checkpoints)} checkpoints")
    for t, _ in jobs:
        print(f"  {t}")
    print()

    for ck in a.checkpoints:
        tag = os.path.basename(ck.rstrip("/\\"))
        print(f"=== {tag} ===")
        tts = Qwen3TTSModel.from_pretrained(
            ck, device_map="cuda:0", dtype=torch.bfloat16,
            attn_implementation="sdpa")
        cap_s = a.max_new_tokens / 12.0   # codec frame rate is 12 Hz
        for name, text in jobs:
            t0 = time.time()
            wavs, sr = tts.generate_custom_voice(
                text=text, speaker=a.speaker,
                max_new_tokens=a.max_new_tokens)
            out = os.path.join(a.out_dir, f"{tag}__{name}.wav")
            sf.write(out, wavs[0], sr)
            dur = len(wavs[0]) / sr
            hit = "RAN TO CAP (no stop token)" if dur >= cap_s * 0.95 else ""
            print(f"  {name:<16} {dur:6.2f}s  gen {time.time() - t0:5.1f}s  "
                  f"{hit}", flush=True)
        del tts
        torch.cuda.empty_cache()

    print(f"\noutputs in {a.out_dir}")


if __name__ == "__main__":
    main()
