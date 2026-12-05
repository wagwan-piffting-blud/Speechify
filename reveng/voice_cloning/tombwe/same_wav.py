"""Are two WAVs sample-identical?  python same_wav.py A.wav B.wav"""
import sys

import numpy as np
import soundfile as sf

a, sa = sf.read(sys.argv[1], dtype="int16")
b, sb = sf.read(sys.argv[2], dtype="int16")
same = sa == sb and len(a) == len(b) and np.array_equal(a, b)
print(f"{sa} Hz {len(a)} vs {sb} Hz {len(b)} samples: {'IDENTICAL' if same else 'DIFFERENT'}")
