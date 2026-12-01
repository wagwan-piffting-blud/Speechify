"""Resumable replacement for Qwen3-TTS finetuning/prepare_data.py.

The upstream script accumulates every encoded utterance in memory and writes
the output file ONCE, at the very end (line 66). A 2,880-utterance run that is
interrupted at 99% therefore produces nothing at all -- which is exactly what
happened here on the first attempt.

This version appends each batch to the output as soon as it is encoded, and on
restart skips any `audio` path already present in the output file. Same
tokenizer, same `audio_codes` field, same output format. Progress is printed
on its own line so it survives being tailed.
"""
import os
import sys
import json
import time
import argparse

import torch

BATCH = 32


def load_done(path):
    done = set()
    if not os.path.exists(path):
        return done
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                done.add(json.loads(line)["audio"])
            except Exception:
                continue
    return done


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--device", default="cuda:0")
    ap.add_argument("--tokenizer_model_path", required=True)
    ap.add_argument("--input_jsonl", required=True)
    ap.add_argument("--output_jsonl", required=True)
    ap.add_argument("--batch", type=int, default=BATCH)
    a = ap.parse_args()

    rows = [json.loads(l) for l in open(a.input_jsonl, encoding="utf-8")]
    done = load_done(a.output_jsonl)
    todo = [r for r in rows if r["audio"] not in done]

    print(f"total {len(rows)}   already encoded {len(done)}   todo {len(todo)}",
          flush=True)
    if not todo:
        print("nothing to do", flush=True)
        return

    from qwen_tts import Qwen3TTSTokenizer
    tok = Qwen3TTSTokenizer.from_pretrained(a.tokenizer_model_path,
                                            device_map=a.device)
    print("tokenizer loaded", flush=True)

    t0 = time.time()
    n = 0
    with open(a.output_jsonl, "a", encoding="utf-8") as out:
        for i in range(0, len(todo), a.batch):
            chunk = todo[i:i + a.batch]
            enc = tok.encode([c["audio"] for c in chunk])
            for code, line in zip(enc.audio_codes, chunk):
                rec = dict(line)
                rec["audio_codes"] = code.cpu().tolist()
                out.write(json.dumps(rec, ensure_ascii=False) + "\n")
            out.flush()
            os.fsync(out.fileno())
            n += len(chunk)
            el = time.time() - t0
            rate = n / max(el, 1e-6)
            eta = (len(todo) - n) / max(rate, 1e-6)
            print(f"encoded {n}/{len(todo)}  {rate:.1f} utt/s  "
                  f"eta {eta / 60:.1f} min", flush=True)
            torch.cuda.empty_cache()

    total = sum(1 for _ in open(a.output_jsonl, encoding="utf-8"))
    print(f"\ndone. {total} lines in {a.output_jsonl}", flush=True)
    if total != len(rows):
        print(f"WARNING: expected {len(rows)}", flush=True)


if __name__ == "__main__":
    main()
