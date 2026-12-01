"""8 kHz alignment copy of a corpus for MFA: <stem>.wav resampled to 8 kHz + <stem>.lab only (MFA would read a
.txt as a second transcript).
  python mk_align8.py CORPUS_DIR OUT_DIR"""
import shutil
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly


def one(args):
    wav, out = args
    x, sr = sf.read(str(wav), dtype="float64")
    if x.ndim > 1:
        x = x.mean(axis=1)
    if sr != 8000:
        x = resample_poly(x, 8000, sr)
    sf.write(str(out / wav.name), np.clip(x, -1, 1), 8000, subtype="PCM_16")
    shutil.copy2(wav.with_suffix(".lab"), out / f"{wav.stem}.lab")


def main():
    src, out = Path(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    wavs = [w for w in sorted(src.glob("*.wav")) if w.with_suffix(".lab").exists()]
    with ProcessPoolExecutor(20) as ex:
        list(ex.map(one, [(w, out) for w in wavs], chunksize=16))
    print(f"{len(wavs)} wav+lab -> {out}")


if __name__ == "__main__":
    main()
