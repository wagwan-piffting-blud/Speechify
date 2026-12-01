"""Where do two WAVs stop matching from the FRONT and from the BACK (end-aligned)? Shows whether a difference is
confined to one region (e.g. a pause of different length) or spreads to the end.
  python tail_align.py A.wav B.wav"""
import sys
import wave

import numpy as np


def load(p):
    with wave.open(p, "rb") as w:
        return np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.int64)


def main():
    a, b = load(sys.argv[1]), load(sys.argv[2])
    n = min(len(a), len(b))
    f = np.nonzero(a[:n] != b[:n])[0]
    front = int(f[0]) if len(f) else n
    ra, rb = a[::-1], b[::-1]
    r = np.nonzero(ra[:n] != rb[:n])[0]
    back = int(r[0]) if len(r) else n
    print(f"len A {len(a)}  B {len(b)}  (B-A {len(b) - len(a)})")
    print(f"match from front: {front} samples; match from back: {back} samples")
    print(f"differing span: A {front}..{len(a) - back} ({len(a) - back - front} samples), "
          f"B {front}..{len(b) - back} ({len(b) - back - front} samples)")


if __name__ == "__main__":
    main()
