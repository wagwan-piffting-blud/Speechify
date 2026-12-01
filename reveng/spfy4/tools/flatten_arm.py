#!/usr/bin/env python3
"""Flatten every s3 probe render at (base, ratio) into a sibling dir, so the
PSOLA-probe CREPE+span machinery can measure the retarget's realized effect.

    /home/wags/.venvs/speechify/bin/python flatten_arm.py <base> <ratio>
    -> data/psola_probe/s3flat_b<base>_r<ratio>/<cue>.wav
Then CREPE (crepe venv):  crepe_dir.py <that dir>
Then measure:             flatten_arm.py --measure <that dir>
"""
import subprocess
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config

EXE = Path(r"/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_f0_flatten")
S3 = config.DATA_DIR / "psola_probe" / "s3"
PD_THRESH = 0.6


def flatten(base, ratio):
    out = config.DATA_DIR / "psola_probe" / f"s3flat_b{base}_r{ratio}"
    out.mkdir(parents=True, exist_ok=True)
    n = 0
    for w in sorted(S3.glob("*.wav")):
        o = out / w.name
        if o.exists():
            continue
        r = subprocess.run([str(EXE), str(w), str(base), str(ratio), str(o)],
                           capture_output=True, text=True)
        if r.returncode == 0:
            n += 1
        else:
            print(f"  FAIL {w.name}: {r.stderr.strip()}")
    print(f"flattened {n} new -> {out}")
    print(f"next: crepe_dir.py {out}")
    return out


def span_of(npy):
    a = np.load(npy)
    f0, pd = a[0], a[1]
    v = (pd > PD_THRESH) & (f0 > 0)
    if v.sum() < 20:
        return None
    st = 1200 * np.log2(f0[v] / 100.0)
    return (np.percentile(st, 95) - np.percentile(st, 5)) / 100.0


def measure(d):
    d = Path(d)
    spans = [span_of(p) for p in d.glob("*.crepe.npy")]
    spans = [s for s in spans if s is not None]
    if not spans:
        print("no crepe npys — run crepe_dir.py first")
        return
    print(f"{d.name}: n={len(spans)} median span {np.median(spans):.2f} st "
          f"(v4 target ~1.5, s3 baseline ~8)")


if __name__ == "__main__":
    if sys.argv[1] == "--measure":
        measure(sys.argv[2])
    else:
        flatten(sys.argv[1], sys.argv[2])
