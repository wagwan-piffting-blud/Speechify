"""Batch-synthesise the gap sentences with the fine-tuned Qwen3-TTS 1.7B.

Source: the 4,342 `st2_*.txt` gap phrases already used for the StyleTTS2
generation pass. Output keeps the SAME stem as its source .txt so the mapping
back is trivial for whoever folds these into the VDB.

Design notes that matter for a job this long:

  - the model is loaded ONCE, not per utterance
  - RESUMABLE: an existing non-empty .wav for a stem is skipped, so a kill
    costs one utterance rather than the run (the same mistake that lost the
    first Qwen encode pass)
  - max_new_tokens is capped; a checkpoint that loses its stop token would
    otherwise run to 4096 tokens = 341 s per line and stall the batch. Any
    output landing on the cap is recorded as suspect in the manifest rather
    than silently shipped.
  - a manifest CSV records stem, text, duration and whether the cap was hit

⚠ Output is 24 kHz (Qwen native). The existing `st2_genph_*.wav` in the build
corpus are 8 kHz. Downsampling later is lossless in the sense that matters;
generating at 8 kHz would throw information away irreversibly. Resample on the
consuming side to whatever the VDB build expects.
"""
import os
import csv
import sys
import glob
import time
import argparse
import warnings

warnings.filterwarnings("ignore")
import torch
import soundfile as sf

CAP = 512          # 512 codec tokens at 12 Hz = 42.7 s, far above any line here


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ckpt", required=True)
    ap.add_argument("--txt-glob", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--speaker", default="donna")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--manifest", default=None)
    ap.add_argument("--batch", type=int, default=16)
    a = ap.parse_args()

    os.makedirs(a.out_dir, exist_ok=True)
    files = sorted(glob.glob(a.txt_glob))
    if a.limit:
        files = files[:a.limit]

    todo = []
    for f in files:
        stem = os.path.splitext(os.path.basename(f))[0]
        out = os.path.join(a.out_dir, stem + ".wav")
        if os.path.exists(out) and os.path.getsize(out) > 1000:
            continue
        text = open(f, encoding="utf-8", errors="replace").read().strip()
        if text:
            todo.append((stem, text, out))

    print(f"{len(files)} sources, {len(files) - len(todo)} already done, "
          f"{len(todo)} to generate", flush=True)
    if not todo:
        print("nothing to do")
        return

    from qwen_tts import Qwen3TTSModel
    t0 = time.time()
    tts = Qwen3TTSModel.from_pretrained(
        a.ckpt, device_map="cuda:0", dtype=torch.bfloat16,
        attn_implementation="sdpa")
    print(f"model loaded in {time.time() - t0:.0f}s", flush=True)

    man = a.manifest or os.path.join(a.out_dir, "manifest.csv")
    new = not os.path.exists(man)
    mf = open(man, "a", newline="", encoding="utf-8")
    mw = csv.writer(mf)
    if new:
        mw.writerow(["stem", "wav", "sr", "seconds", "hit_cap", "text"])

    # Batched generation is worth 15x here: measured 6.0 utt/min at batch 1
    # versus 92.8 utt/min at batch 16 on the 4070 Ti Super. A batch that throws
    # falls back to one-at-a-time so a single bad line cannot lose 16 outputs.
    cap_s = CAP / 12.0
    t0 = time.time()
    n_cap = n_done = 0
    B = a.batch

    def emit(stem, text, out, w, sr):
        nonlocal n_cap
        sf.write(out, w, sr)
        dur = len(w) / sr
        hit = dur >= cap_s * 0.95
        n_cap += int(hit)
        mw.writerow([stem, out.replace("\\", "/"), sr, round(dur, 3),
                     int(hit), text])

    for s in range(0, len(todo), B):
        chunk = todo[s:s + B]
        texts = [c[1] for c in chunk]
        try:
            wavs, sr = tts.generate_custom_voice(
                text=texts, speaker=[a.speaker] * len(texts),
                max_new_tokens=CAP)
            for (stem, text, out), w in zip(chunk, wavs):
                emit(stem, text, out, w, sr)
        except Exception as e:
            print(f"  batch at {s} failed ({type(e).__name__}), "
                  f"retrying singly", flush=True)
            for stem, text, out in chunk:
                try:
                    wavs, sr = tts.generate_custom_voice(
                        text=text, speaker=a.speaker, max_new_tokens=CAP)
                    emit(stem, text, out, wavs[0], sr)
                except Exception as e2:
                    print(f"    {stem}: FAILED {type(e2).__name__}: {e2}",
                          flush=True)
        n_done += len(chunk)
        mf.flush()
        el = time.time() - t0
        rate = n_done / max(el, 1e-9)
        print(f"  {n_done}/{len(todo)}  {rate * 60:.1f} utt/min  "
              f"eta {(len(todo) - n_done) / max(rate, 1e-9) / 60:.0f} min  "
              f"cap_hits {n_cap}", flush=True)

    mf.close()
    el = time.time() - t0
    print(f"\ndone: {len(todo)} utterances in {el / 60:.1f} min "
          f"({len(todo) / max(el, 1) * 60:.1f} utt/min)")
    print(f"cap hits (suspect, no stop token): {n_cap}")
    print(f"manifest: {man}")


if __name__ == "__main__":
    main()
