"""End to end: the engine in learned 2.1.5 mode (SPFY_S215_MODEL) on a clip's raw text, against the Python selector
on the same clip, both choosing one stretch per phrase with nothing known.
  prep   OUT_DIR STEM [STEM ...]   OUT_DIR/fe/<stem>.fe (links) for tom_chain.py --predict
  run    OUT_DIR MODEL.s215        engine on every OUT_DIR/fe clip's text -> OUT_DIR/engine/<stem>.txt ("slot unit"),
                                   compared with OUT_DIR/golden/<stem>.npz (tom_chain.py --predict ... --golden)
  source tom_env.sh; python s215_e2e.py prep|run ..."""
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

import donna_census as DC
from tom_choice import FE, VD
from tom_decode import TEXTS


def engine(job):
    stem, out, model = job
    dump = out / "engine" / f"{stem}.txt"
    if dump.exists():
        dump.unlink()
    tf = out / "engine" / f"{stem}.in.txt"
    tf.write_text(DC.crs_times((TEXTS / f"{stem}.txt").read_text(encoding="utf-8", errors="replace")), encoding="utf-8")
    env = {**{k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}, "SPFY_S215_MODEL": str(model), "SPFY_S215_DUMP": str(dump)}
    r = subprocess.run([DC.NA.SYNTH, "-s", "--no-update-check", "-f", str(tf), str(VD), str(out / "engine" / f"{stem}.wav")],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=3600)
    return stem, r.returncode, r.stderr[-300:]


def main():
    out = Path(sys.argv[2])
    if sys.argv[1] == "prep":
        (out / "fe").mkdir(parents=True, exist_ok=True)
        for stem in sys.argv[3:]:
            dst = out / "fe" / f"{stem}.fe"
            if not dst.exists():
                os.symlink(FE / f"{stem}.fe", dst)
        print(f"{len(sys.argv) - 3} clips linked in {out / 'fe'}")
        return
    model = Path(sys.argv[3])
    (out / "engine").mkdir(parents=True, exist_ok=True)
    stems = sorted(p.stem for p in (out / "fe").glob("*.fe"))
    with ThreadPoolExecutor(min(len(stems), 8)) as ex:
        res = list(ex.map(engine, [(s, out, model) for s in stems]))
    tot = bad = 0
    for stem, rc, err in res:
        dump = out / "engine" / f"{stem}.txt"
        g = np.load(out / "golden" / f"{stem}.npz", allow_pickle=True)
        ref = {}
        for i in range(int(g["n_stretch"])):
            ref.update({int(s): int(u) for s, u in zip(g[f"{i}_slots"], g[f"{i}_picks"])})
        if rc != 0 or not dump.exists():
            print(f"{stem}: the engine made no choice list (exit {rc}) {err.strip()[-160:]}")
            continue
        mine = {int(a): int(b) for a, b in (ln.split() for ln in dump.read_text().splitlines())}
        n = len(g["st_name"]) * 2
        diff = [s for s in range(n) if mine.get(s, -1) != ref.get(s, -1)]
        tot += n
        bad += len(diff)
        print(f"{stem}: {n} half-phones, engine chose {sum(v >= 0 for v in mine.values())}, Python {sum(v >= 0 for v in ref.values())}; {len(diff)} differ"
              + (f" (first at slot {diff[0]}: engine {mine.get(diff[0], -1)}, Python {ref.get(diff[0], -1)})" if diff else ""))
    print(f"TOTAL: {bad} of {tot} half-phones differ")


if __name__ == "__main__":
    main()
