"""Generalised walk vs spfy_wsola_push_engine on identical input + plan.

Arms: eng = spfy_wsola_push_engine, num = generalised walk with the engine's
ms/float32 numerics, gen = generalised walk in double samples (what ships).
eng vs num must be <= 1 LSB everywhere (int16 vs float rounding only): that is
the logic check. eng vs gen shows what the numerics alone move.
"""
import subprocess
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

from rfx_paths import EXE, WORK  # noqa: E402

OUT = WORK / "control"
OUT.mkdir(parents=True, exist_ok=True)


def run(args):
    r = subprocess.run([EXE] + args, capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit(f"FAIL {args}: {r.stderr}")


def cmp(a, b):
    m = min(len(a), len(b))
    d = np.abs(a[:m].astype(np.int32) - b[:m].astype(np.int32))
    return int(d.max()) if m else -1, int((d > 1).sum())


def main():
    src = Path(sys.argv[1])
    phn = src.with_suffix(".phn")
    print(f"{'rate':>5} {'labels':>6} {'eng_n':>7} {'num_n':>7} {'gen_n':>7} "
          f"{'num_max':>8} {'num>1':>6} {'gen_max':>8} {'gen>1':>6}")
    bad = 0
    for lab in (None, phn):
        for rate in (33, 50, 75, 90, 100, 110, 150, 200, 300):
            tag = f"{rate}_{'lab' if lab else 'uni'}"
            e, n, g = (OUT / f"{k}_{tag}.wav" for k in ("eng", "num", "gen"))
            extra = ["--labels", str(lab)] if lab else []
            run([str(src), str(e), str(rate), "--engine"] + extra)
            run([str(src), str(n), str(rate), "--pcm16", "--engine-numerics"] + extra)
            run([str(src), str(g), str(rate), "--pcm16"] + extra)
            ea, _ = sf.read(e, dtype="int16")
            na, _ = sf.read(n, dtype="int16")
            ga, _ = sf.read(g, dtype="int16")
            nm, nc = cmp(ea, na)
            gm, gc = cmp(ea, ga)
            if len(ea) != len(na) or nm > 1:
                bad += 1
            print(f"{rate:>5} {('phn' if lab else 'none'):>6} {len(ea):>7} {len(na):>7} "
                  f"{len(ga):>7} {nm:>8} {nc:>6} {gm:>8} {gc:>6}")
    print(f"\nlogic check (eng vs num): {'PASS' if bad == 0 else f'FAIL on {bad} rows'}")


if __name__ == "__main__":
    main()
