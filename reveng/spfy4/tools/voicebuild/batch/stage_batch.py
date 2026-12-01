#!/usr/bin/env python3
"""Stage the context-fill batch into corpus shape: 8 kHz, named, with its text.

Same shape as the gap2 staging that worked. The corpus is 8 kHz 16-bit mono and
StyleTTS2 emits 24 kHz, so resample here -- alignment happens at 8 kHz because
the EAR overruled a duration measurement that argued for 16, and the VDB is
8 kHz u-law regardless.

Naming must be `st2_genph_NNNN`: `vb_corpus.c:1002` sets `is_rvc` on the `st2_`
prefix, and without it these would compete against her real audio instead of
deferring to it under --rvc-policy prefer-real.

⛔ --src is separate from the batch dir on purpose. `prep_stage.py` writes
bare-named hardlinks to <batch>\\bare because our render stems already carry the
`st2_` prefix this script prepends, and the previous way of connecting the two
was to RENAME <batch>\\wavs out of the way. Renaming the pristine render output
to feed the next stage is how this pipeline lost a dictionary and skipped a
repair pass; point the stage at the directory it should read instead.
"""
import argparse
import os
import sys
import wave
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import soundfile as sf
import librosa

SR = 8000


def one(job):
    src, dst_wav, dst_txt, text = job
    y, sr = sf.read(src, dtype="float32")
    if y.ndim > 1:
        y = y.mean(axis=1)
    if sr != SR:
        y = librosa.resample(y, orig_sr=sr, target_sr=SR, res_type="soxr_hq")
    peak = float(np.max(np.abs(y))) if y.size else 0.0
    if peak > 0.999:
        y = y * (0.999 / peak)
    sf.write(dst_wav, y, SR, subtype="PCM_16")
    with open(dst_txt, "w", encoding="utf-8") as f:
        f.write(text + "\n")
    return len(y) / SR


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("batch", nargs="?", default=r"/home/wags/ctmp/st2_gap3")
    ap.add_argument("--src", default=None, help=r"default <batch>\wavs")
    ap.add_argument("--txt", default=None,
                    help=r"default <batch>\texts_all.txt")
    ap.add_argument("--dst", default=None, help=r"default <batch>\staged")
    ap.add_argument("--workers", type=int, default=20)
    a = ap.parse_args()

    src_dir = a.src or os.path.join(a.batch, "wavs")
    txt = a.txt or os.path.join(a.batch, "texts_all.txt")
    dst = a.dst or os.path.join(a.batch, "staged")
    os.makedirs(dst, exist_ok=True)

    lines = {}
    with open(txt, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and "|" in line:
                i, t = line.split("|", 1)
                lines[i] = t

    jobs, missing = [], []
    for i, t in sorted(lines.items()):
        s = os.path.join(src_dir, i + ".wav")
        if not os.path.exists(s):
            missing.append(i)
            continue
        stem = "st2_" + i
        jobs.append((s, os.path.join(dst, stem + ".wav"),
                     os.path.join(dst, stem + ".txt"), t))

    tot = 0.0
    with ProcessPoolExecutor(max_workers=a.workers) as ex:
        for d in ex.map(one, jobs, chunksize=8):
            tot += d
    print(f"staged {len(jobs)} pairs to {dst}")
    print(f"  {tot / 60.0:.1f} min of audio at {SR} Hz")
    if missing:
        print(f"⛔ {len(missing)} texts had NO WAV under {src_dir}: "
              f"{', '.join(missing[:5])}{' ...' if len(missing) > 5 else ''}")

    p = sorted(os.path.join(dst, x) for x in os.listdir(dst)
               if x.endswith(".wav"))[0]
    with wave.open(p) as w:
        print(f"  spot check: {os.path.basename(p)} {w.getframerate()} Hz "
              f"{w.getnchannels()}ch {w.getsampwidth() * 8}bit "
              f"{w.getnframes() / w.getframerate():.2f}s")
    return 2 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
