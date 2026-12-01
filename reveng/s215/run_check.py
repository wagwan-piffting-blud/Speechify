"""Does a given run of consecutive voice units sit in a clip near a given time? Sample-level check, no decode:
the run's audio is slid over the clip within +-WIN ms of the time, the best correlation is printed (a run 2.1.5
really played reads 0.8+ on voiced audio; chance on speech of the same pitch is around 0.3-0.6).
  source tom_env.sh; MTCUF_DATA=/home/wags/Documents/mtcuf/data python run_check.py STEM TIME_S A-B [C-D ...] [--win 80]"""
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, "/home/wags/Documents/mtcuf")
from mtcuf import voicedb  # noqa: E402

from tom_choice import arg  # noqa: E402

WAV = Path("/mnt/d/__crs/wayback_by_speaker/tom")


def main():
    stem, t = sys.argv[1], float(sys.argv[2])
    win = int(float(arg("--win", 80)) * 8)
    st, du = (x.astype(np.int64) for x in voicedb.units()[:2])
    pcm = voicedb.tom8_pcm()
    wav = Path(arg("--wav", str(WAV / f"{stem}.wav")))
    y, sr = sf.read(wav, dtype="float32")
    if y.ndim > 1:
        y = y.mean(axis=1)
    for a in sys.argv[3:]:
        if a.startswith("--") or "-" not in a:
            continue
        lo, hi = (int(x) for x in a.split("-"))
        seg = pcm[st[lo]:st[hi] + du[hi]]
        g = int(t * 8000)
        best = (-2.0, 0)
        for o in range(max(0, g - win), min(len(y) - len(seg), g + win)):
            w = y[o:o + len(seg)]
            c = float(np.dot(w, seg) / (np.linalg.norm(w) * np.linalg.norm(seg) + 1e-9))
            best = max(best, (abs(c), o))
        print(f"units {lo}-{hi} ({len(seg) / 8:.0f} ms): best correlation {best[0]:.2f} at {best[1] / 8000:.3f} s")


if __name__ == "__main__":
    main()
