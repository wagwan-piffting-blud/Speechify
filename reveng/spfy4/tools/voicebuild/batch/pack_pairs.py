"""Fold each blind A/B into ONE file: clip a, a beat of silence, clip b.

Two files per pair means fifty-six things to open and a chance of playing them
out of order, which corrupts the label. One file per pair means the listener
plays it once and writes a or b.
"""
import glob
import os
import sys
import wave

import numpy as np

SR = 8000


def rd(p):
    w = wave.open(p)
    return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)


def main():
    src, dst = sys.argv[1], sys.argv[2]
    os.makedirs(dst, exist_ok=True)
    gap = np.zeros(int(0.55 * SR), dtype=np.int16)
    n = 0
    for pa in sorted(glob.glob(os.path.join(src, "*_a.wav"))):
        tag = os.path.basename(pa)[:-6]
        pb = os.path.join(src, tag + "_b.wav")
        if not os.path.exists(pb):
            continue
        out = np.concatenate([rd(pa), gap, rd(pb)])
        w = wave.open(os.path.join(dst, f"pair{tag}.wav"), "wb")
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(out.tobytes())
        w.close()
        n += 1
    print(f"{n} pair files -> {dst}")


if __name__ == "__main__":
    main()
