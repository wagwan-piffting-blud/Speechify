"""A stretch of any recording made into a reference clip for real_vs_model.py: cut, transcribed (faster-whisper
large-v3), and its words timed by the forced aligner (fa_align.py).
  N=/home/wags/.venvs/speechify/lib/python3.13/site-packages/nvidia
  LD_LIBRARY_PATH=$N/cublas/lib:$N/cudnn/lib python yt_ref.py SRC_AUDIO OUT_DIR STEM [--from S] [--to S]
     (Whisper runs on the GPU; its CUDA libraries are in the venv but not on the loader's path)
  -> OUT_DIR/STEM.wav (16 kHz mono), STEM.txt (the transcript, one line), STEM.TextGrid (words tier)
Prints the transcript with a time every sentence, so the stretch can be narrowed with --from / --to."""
import subprocess
import sys
from pathlib import Path

import soundfile as sf


def arg(name, default):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def main():
    src, out, stem = sys.argv[1], Path(sys.argv[2]), sys.argv[3]
    out.mkdir(parents=True, exist_ok=True)
    wav = out / f"{stem}.wav"
    cut = (["-ss", arg("--from", "0")] if "--from" in sys.argv else []) + (["-to", arg("--to", "0")] if "--to" in sys.argv else [])
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *cut, "-i", src, "-ac", "1", "-ar", "16000", str(wav)], check=True)
    from faster_whisper import WhisperModel
    m = WhisperModel("large-v3", device="cuda", compute_type="float16")
    segs, _ = m.transcribe(str(wav), language="en", beam_size=5, vad_filter=False)
    parts = []
    for s in segs:
        print(f"   {s.start:6.1f}-{s.end:6.1f}  {s.text.strip()}")
        parts.append(s.text.strip())
    text = " ".join(" ".join(parts).split())
    (out / f"{stem}.txt").write_text(text + "\n")
    del m
    import fa_align as FA
    words = [w.strip(".,;:!?\"()") for w in text.split()]
    iv = FA.align(wav, [w for w in words if w])
    FA.write_grid(out / f"{stem}.TextGrid", [(w.lower(), a, b, s) for w, a, b, s in iv], sf.info(str(wav)).duration)
    print(f"{stem}: {len(iv)} words timed; {out / (stem + '.TextGrid')}")


if __name__ == "__main__":
    main()
