"""Does a model play what the user's ear settled on? Every pin entry's phrase (pins_to_clips.py) is rendered and the
units at the pinned half-phones compared: exactly the pin's unit, or one that should sound like it (same sound, pitch
within 3 stored steps, length within 1.3x). Given for the entries used in training and for the held-back ones.
  S215_VD=VOICE python pin_score.py PINS_DIR OUT_DIR VIN VDB VCF NAME=MODEL.s215[;VAR=VALUE...] ...
     renders are kept in OUT_DIR/NAME/"""
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from rank_fit import Voice
from tom_choice import VD

SYNTH = "/home/wags/ctmp/spfy_build_chk/src/cli/spfy_synth"
HERE = Path(__file__).parent


def main():
    pins, out, vargs = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3:6]
    models, extra = [], {}
    for x in sys.argv[6:]:
        name, rest = x.split("=", 1)
        model, *vs = rest.split(";")
        models.append((name, model))
        extra[name] = dict(q.split("=", 1) for q in vs)
    sets = {"training": sorted(pins.glob("dense/*.json")), "held back": sorted(pins.glob("test_dense/*.json"))}
    env = {**{k: x for k, x in os.environ.items() if not k.startswith("SPFY_")}, "OMP_NUM_THREADS": "5"}

    def render(job):
        name, model, f = job
        if not (out / name / f"{f.stem}.words.json").exists():
            subprocess.run([sys.executable, str(HERE / "word_pitch.py"), SYNTH, str(out / name), str(pins / "txt" / f"{f.stem}.txt"), *vargs, "--model", model,
                            "--words", "zzz"], capture_output=True, env={**env, **extra[name]})

    with ThreadPoolExecutor(4) as ex:
        list(ex.map(render, [(n, m, f) for n, m in models for fs in sets.values() for f in fs]))
    vo = Voice(VD)
    mid = np.where(vo.f0_start > 20, vo.f0_start, 0).astype(float)
    dur = np.maximum(vo.dur_like.astype(float), 1.0)
    pc = vo.phone_center
    print(f"{'model':18} | " + " | ".join(f"{k}: half-phones  exact  sounds alike  whole words" for k in sets))
    for name, _ in models:
        cells = []
        for fs in sets.values():
            n = ex_ = alike = wn = wex = miss = 0
            for f in fs:
                wj = out / name / f"{f.stem}.words.json"
                if not wj.exists():
                    miss += 1
                    continue
                d = json.loads(f.read_text())
                lab = {2 * q["p"] + q["h"]: q["unit"] for q in d["positions"] if q["unit"] >= 0}
                s = 0
                for x in json.loads(wj.read_text()):
                    us = x["units"]
                    g = [lab.get(s + k) for k in range(len(us))]
                    s += len(us)
                    if any(v is None for v in g):
                        continue
                    wn += 1
                    wex += g == us
                    for a, b in zip(g, us):
                        n += 1
                        ex_ += a == b
                        alike += a == b or (pc[a] == pc[b] and (mid[a] > 0) == (mid[b] > 0) and abs(mid[a] - mid[b]) <= 3 and abs(np.log(dur[a] / dur[b])) <= np.log(1.3))
            cells.append(f"{n:22d} {100 * ex_ / max(n, 1):5.1f}% {100 * alike / max(n, 1):12.1f}% {100 * wex / max(wn, 1):11.1f}%" + (f" ({miss} not rendered)" if miss else ""))
        print(f"{name:18} | " + " | ".join(cells), flush=True)


if __name__ == "__main__":
    main()
