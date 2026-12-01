"""Render text through fine-tuned Qwen3-TTS checkpoints, on the pod.

Same texts as every earlier arm so results stay comparable, plus held-out
lines the model never trained on. max_new_tokens is capped so a checkpoint
that has lost its stop token fails fast and visibly instead of looking like a
hang -- an output landing on cap/12 seconds did not stop on its own.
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
    ap.add_argument("--heldout", default="/workspace/heldout.jsonl")
    ap.add_argument("--n-heldout", type=int, default=2)
    ap.add_argument("--max-new-tokens", type=int, default=512)
    ap.add_argument("--attn", default="sdpa")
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
    cap_s = a.max_new_tokens / 12.0
    print(f"{len(jobs)} texts x {len(a.checkpoints)} checkpoints "
          f"(cap {a.max_new_tokens} tok = {cap_s:.1f}s)", flush=True)

    for ck in a.checkpoints:
        tag = os.path.basename(ck.rstrip("/"))
        print(f"=== {tag} ===", flush=True)
        tts = Qwen3TTSModel.from_pretrained(
            ck, device_map="cuda:0", dtype=torch.bfloat16,
            attn_implementation=a.attn)
        for name, text in jobs:
            t0 = time.time()
            wavs, sr = tts.generate_custom_voice(
                text=text, speaker=a.speaker,
                max_new_tokens=a.max_new_tokens)
            out = os.path.join(a.out_dir, f"{tag}__{name}.wav")
            sf.write(out, wavs[0], sr)
            dur = len(wavs[0]) / sr
            flag = "RAN TO CAP (no stop token)" if dur >= cap_s * 0.95 else ""
            print(f"  {name:<16} {dur:6.2f}s  gen {time.time() - t0:5.1f}s  "
                  f"{flag}", flush=True)
        del tts
        torch.cuda.empty_cache()

    print(f"\noutputs in {a.out_dir}", flush=True)


if __name__ == "__main__":
    main()
