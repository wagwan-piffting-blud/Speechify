"""The raw recording of a list of units, one after the other, as a wav (8 kHz, from the decoder's copy of the
inventory): to hear what a set of unit numbers is.
  MTCUF_DATA=VOICE/mtcuf_data python units_wav.py OUT.wav UNIT [UNIT ...]"""
import sys

import numpy as np
import soundfile as sf

sys.path.insert(0, "/home/wags/Documents/mtcuf")
from mtcuf import voicedb  # noqa: E402


def main():
    st, du, lab, labs = voicedb.units()
    x = voicedb.tom8()
    units = [int(u) for u in sys.argv[2:]]
    y = np.concatenate([np.asarray(x[st[u]:st[u] + du[u]]) for u in units])
    y = y / (np.abs(y).max() + 1e-9) * 0.8
    sf.write(sys.argv[1], np.r_[np.zeros(800, np.float32), y.astype(np.float32), np.zeros(800, np.float32)], 8000, subtype="PCM_16")
    print(f"{sys.argv[1]}: " + " ".join(f"{u}({labs[lab[u]]},{du[u] / 8:.0f}ms)" for u in units))


if __name__ == "__main__":
    main()
