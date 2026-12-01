"""The raw pitch track of a real recording inside chosen words (word tier of the TextGrid), to see whether a word
measured far from the clip's median is really spoken there or is a tracker error (octave jump on creak, noise).
  python word_f0_raw.py FA_DIR STEM WORD[,WORD...] [--floor 60] [--ceil 260] [--cut OUT_DIR]
Per occurrence: the interval, the clip's median pitch, and the voiced frames' pitch (Hz) at 10 ms steps with two
trackers (autocorrelation and cross-correlation). --cut writes the word with 0.6 s either side as OUT_DIR/STEM_WORD_N.wav."""
import sys
from pathlib import Path

import numpy as np
import parselmouth

from real_vs_model import tg_words


def arg(name, default):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def main():
    fa, stem, want = Path(sys.argv[1]), sys.argv[2], sys.argv[3].lower().split(",")
    floor, ceil = float(arg("--floor", 60)), float(arg("--ceil", 260))
    cut = arg("--cut", "")
    snd = parselmouth.Sound(str(fa / f"{stem}.wav"))
    ac = snd.to_pitch_ac(time_step=0.01, pitch_floor=floor, pitch_ceiling=ceil)
    cc = snd.to_pitch_cc(time_step=0.01, pitch_floor=floor, pitch_ceiling=ceil)
    fa_, fc = ac.selected_array["frequency"], cc.selected_array["frequency"]
    ta = ac.xs()
    print(f"clip median {np.median(fa_[fa_ > 0]):.0f} Hz (autocorrelation), {np.median(fc[fc > 0]):.0f} Hz (cross-correlation)")
    words = tg_words(fa / f"{stem}.TextGrid")
    seen = {}
    for k, (w, t0, t1) in enumerate(words):
        wl = w.lower().strip(".,")
        if wl not in want:
            continue
        seen[wl] = seen.get(wl, 0) + 1
        ctx = " ".join(x[0] for x in words[max(k - 3, 0):k]) + f" [{w}] " + " ".join(x[0] for x in words[k + 1:k + 3])
        m = (ta >= t0) & (ta <= t1)
        print(f"{t0:7.2f}-{t1:7.2f}  {ctx}")
        print("      ac: " + " ".join(f"{x:.0f}" if x > 0 else "-" for x in fa_[m]))
        print("      cc: " + " ".join(f"{x:.0f}" if x > 0 else "-" for x in fc[: len(ta)][m[: len(fc)]]))
        if cut:
            Path(cut).mkdir(parents=True, exist_ok=True)
            snd.extract_part(max(t0 - 0.6, 0.0), min(t1 + 0.6, snd.xmax)).save(str(Path(cut) / f"{stem}_{wl}_{seen[wl]}.wav"), "WAV")


if __name__ == "__main__":
    main()
