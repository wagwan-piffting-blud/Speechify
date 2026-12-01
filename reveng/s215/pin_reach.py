"""Why does a model not play a pinned unit: is the unit not even among the candidates the selector weighs at that
half-phone (it cannot be chosen, whatever the training), or is it there and something else wins?
  S215_VD=VOICE python pin_reach.py PINS_DIR dense|test_dense MODEL.s215 VIN VDB VCF
Per pinned half-phone: in the candidates or not; when not, whether the pinned unit is of another sound than the slot
(by the voice's labels) and whether its sound may stand in for the slot's at all (compat_sounds)."""
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ccos_cmp import load
from rank_fit import Voice
from tom_choice import VD

SYNTH = "/home/wags/ctmp/spfy_build_chk/src/cli/spfy_synth"


def main():
    pins, which, model, vargs = Path(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4:7]
    vo = Voice(VD)
    labels, _ = load(next(VD.glob("*.vin")))
    env = {**{k: x for k, x in os.environ.items() if not k.startswith("SPFY_")}, "OMP_NUM_THREADS": "5", "SPFY_S215_MODEL": model}

    def one(f):
        text = " ".join((pins / "txt" / f"{f.stem}.txt").read_text().split())
        with tempfile.TemporaryDirectory() as td:
            cf, df = Path(td) / "c.txt", Path(td) / "d.txt"
            subprocess.run([SYNTH, "--no-update-check", *vargs, text, str(Path(td) / "o.wav")], capture_output=True,
                           env={**env, "SPFY_S215_DUMP_CANDS": str(cf), "SPFY_S215_DUMP": str(df)}, cwd="/home/wags/Documents/Speechify")
            if not cf.exists() or not df.exists():
                return None
            cands = {}
            for ln in cf.read_text().splitlines():
                if not ln.startswith("#"):
                    v = ln.split()
                    cands.setdefault(int(v[0]), set()).add(int(v[1]))
            picks = [int(ln.split()[1]) for ln in df.read_text().splitlines()]
        d = json.loads(f.read_text())
        fe = (pins / "fe" / f"{f.stem}.fe").read_text(encoding="utf-8", errors="replace")
        ph = [p for tok in re.findall(r"<[^>]*>", fe) for p in re.findall(r"([a-z]+)\(p", tok)]
        if 2 * len(ph) != len(picks):
            return "structure"
        return [(q["unit"], q["unit"] in cands.get(2 * q["p"] + q["h"], ()), picks[2 * q["p"] + q["h"]] == q["unit"], ph[q["p"]]) for q in d["positions"] if q["unit"] >= 0]

    files = sorted(pins.glob(f"{which}/*.json"))
    with ThreadPoolExecutor(4) as ex:
        res = list(ex.map(one, files))
    c = Counter()
    for r in res:
        if r is None:
            c["entries not rendered"] += 1
        elif r == "structure":
            c["entries whose render has another structure than the training text (text rules at run time)"] += 1
        else:
            for u, inc, same, slot_ph in r:
                c["pinned half-phones"] += 1
                c["   among the candidates"] += inc
                c["      and chosen"] += same
                if not inc:
                    c["   NOT a candidate: the pinned unit is of the slot's own sound" if labels[int(vo.phone_center[u])] == slot_ph else "   NOT a candidate: the pinned unit is of ANOTHER sound"] += 1
    for k, v in c.items():
        print(f"{k}: {v}")


if __name__ == "__main__":
    main()
