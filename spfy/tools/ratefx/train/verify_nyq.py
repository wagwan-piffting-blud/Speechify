"""Nyquist plugin output vs the C reference, and its detector vs Python's.

    python verify_nyq.py <nyq_out.wav> <in.wav> <rate> <nyq.plan> [--detector]

Audio: the C walk is run on the plan the plugin dumped (--whole-phones, so
unit boundaries are identical) and compared sample by sample. Audacity exports
16-bit with dither, so a true match shows a few LSB of noise; a walk
divergence shows up as thousands.
Detector: plosive segments from the dumped plan vs rf/train_detector's batch
post-process on the same audio.
"""
import pickle
import subprocess
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).parent))
import rfx_features as rf  # noqa: E402
import train_detector as td  # noqa: E402

from rfx_paths import EXE, model_path  # noqa: E402


def segs_from_plan(p):
    out = []
    for line in Path(p).read_text().splitlines():
        s, e, fl = (int(v) for v in line.split()[:3])
        if fl:
            out.append((s, e))
    return out


def main():
    nyq, src, rate, plan = sys.argv[1:5]
    ref = Path(nyq).with_name(Path(nyq).stem + "_cref.wav")
    r = subprocess.run([EXE, src, str(ref), rate, "--labels", plan, "--whole-phones"],
                       capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit(r.stderr)
    a, sr = sf.read(nyq, dtype="float64")
    b, _ = sf.read(ref, dtype="float64")
    if a.ndim > 1:
        a, b = a[:, 0], b[:, 0]
    m = min(len(a), len(b))
    d = np.abs(a[:m] - b[:m]) * 32768.0
    corr = float(np.corrcoef(a[:m], b[:m])[0, 1])
    print(f"audio: nyq {len(a)} vs C {len(b)} samples; max|d| {d.max():.1f} LSB, "
          f"p99.9 {np.percentile(d, 99.9):.1f} LSB, >16 LSB: {(d > 16).sum()}, corr {corr:.6f}")
    if "--detector" in sys.argv:
        x, sr0 = sf.read(src, dtype="float64")
        if x.ndim > 1:
            x = x.mean(axis=1)
        mdl = pickle.load(open(model_path(), "rb"))
        F, _ = rf.feature_matrix(x, sr0)
        s, e = td.postprocess(mdl["clf"].predict_proba(F)[:, 1], *mdl["pp"])
        hop, win = rf.geometry(sr0)
        py = [(int(a0) * hop + win // 2, min(len(x), int(b0) * hop + win // 2))
              for a0, b0 in zip(s, e)]
        ny = segs_from_plan(plan)
        print(f"detector: python {len(py)} segs, nyquist {len(ny)} segs, "
              f"identical: {py == ny}")
        if py != ny:
            for i in range(max(len(py), len(ny))):
                pa = py[i] if i < len(py) else None
                na = ny[i] if i < len(ny) else None
                if pa != na:
                    print(f"  #{i}: python {pa}  nyquist {na}")


if __name__ == "__main__":
    main()
