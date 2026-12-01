"""The real engine's own prosody targets per half-phone slot, for every Tom clip: the duration and pitch means and
variances its decision trees predict (cost dump fields dm, dv, fm, fv), which the engine scores each candidate's
duration and pitch against. One .npy per clip: float32 (n_slots, 5) = dm, dv, fm, fv, vact; NaN where the engine gave
no candidates. Slots are the non-pause half-phones in order (same indexing as the dense gold: 2 * phone + half).
  source tom_env.sh; python slot_targets.py OUT_DIR [--threads 14] [--clips N]"""
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from tqdm import tqdm

import donna_census as DC
from tom_choice import DENSE, FE, VD, arg
from tom_decode import TEXTS, fe_struct


FE_DIR = Path(arg("--fe", str(FE)))
TXT_DIR = Path(arg("--texts", str(TEXTS)))


def one(job):
    stem, out = job
    f = out / f"{stem}.npy"
    if f.exists():
        return 1, 0.0
    st = fe_struct(FE_DIR / f"{stem}.fe")
    text = DC.crs_times((TXT_DIR / f"{stem}.txt").read_text(encoding="utf-8", errors="replace"))
    _, slots = DC.render(VD, text, {})
    if len(slots) != 2 * len(st):
        return 0, 0.0
    a = np.full((len(slots), 5), np.nan, np.float32)
    spread = 0.0
    for i, s in enumerate(slots):
        cs = list(s["comps"].values())
        if cs:
            v = np.array([[c["dm"], c["dv"], c["fm"], c["fv"], c["vact"]] for c in cs], np.float64)
            a[i] = v[0]
            spread = max(spread, float(np.abs(v[:, :4] - v[0, :4]).max()))
    np.save(f, a)
    return 1, spread


def main():
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    stems = sorted(p.stem for p in FE_DIR.glob("*.fe")) if "--fe" in sys.argv else sorted(p.stem for p in DENSE.glob("*.json") if (FE / f"{p.stem}.fe").exists())
    mx = int(arg("--clips", 0))
    if mx:
        stems = stems[:mx]
    ok = 0
    worst = 0.0
    with ThreadPoolExecutor(int(arg("--threads", 14))) as ex:
        for r, sp in tqdm(ex.map(one, [(s, out) for s in stems]), total=len(stems), mininterval=30):
            ok += r
            worst = max(worst, sp)
    print(f"{ok} of {len(stems)} clips written to {out}; largest difference of a target between candidates of one slot: {worst:.4f}")


if __name__ == "__main__":
    main()
