"""Model-guided decode, the test: the learned 2.1.5 selector says which unit each half-phone of a clip's text should
be; the decoder then only has to CHECK that against the off-air audio instead of finding one unit among thousands.
Per clip the engine is run in learned mode (retail Tom + tom.s215) and two shortlist folders are written for
mtcuf/tools/wb_dense.py --cands:
   OUT/cands      per half-phone: the selector's unit + 20 random units of the same sound and half (decoys)
   OUT/cands_ctl  per half-phone: a random unit of the same sound IN PLACE of the selector's + the same 20 decoys
                  (nothing in this list was played except by chance: what the decoder "confirms" here is its error)
OUT/picks.json {stem: {slot: [selector's unit, the stand-in used in cands_ctl]}}.
  source tom_env.sh; MTCUF_DATA=/home/wags/Documents/mtcuf/data python guided_cands.py CLIPS_DIR FE_DIR OUT_DIR [--model FILE.s215]"""
import json
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

import donna_census as DC
from rank_fit import Voice
from tom_choice import VD, arg

SYNTH = "/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth"
MODEL = arg("--model", "/home/wags/ctmp/s2lab/s215model/tom.s215")
ND = 20


def predicted(text):
    env = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    with tempfile.TemporaryDirectory() as td:
        tf, dump = Path(td) / "t.txt", Path(td) / "d.txt"
        tf.write_text(text, encoding="utf-8")
        subprocess.run([SYNTH, "-s", "--no-update-check", "-f", str(tf), *DC.voice_args(VD), str(Path(td) / "o.wav")], capture_output=True,
                       env={**env, "SPFY_S215_MODEL": MODEL, "SPFY_S215_DUMP": str(dump)}, cwd="/home/wags/Documents/Speechify")
        return [int(ln.split()[1]) for ln in dump.read_text().splitlines()] if dump.exists() else []


def main():
    clips, fe_dir, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    for d in ("cands", "cands_ctl"):
        (out / d).mkdir(parents=True, exist_ok=True)
    vo = Voice(VD)
    cls = vo.phone_center * 2 + vo.is_first_half
    members = {c: np.flatnonzero(cls == c) for c in np.unique(cls)}
    rng = np.random.default_rng(11)
    stems = sorted(p.stem for p in fe_dir.glob("*.fe") if all((clips / f"{p.stem}{e}").exists() for e in (".txt", ".wav", ".TextGrid")))
    if arg("--stems-json", ""):
        # only the clips that are keys of this JSON (e.g. a voice's held-out clips: s215model/TAG/9_picks.json)
        want = set(json.loads(Path(arg("--stems-json", "")).read_text()))
        stems = [s for s in stems if s in want]
    mx = int(arg("--max", 0))
    if mx and len(stems) > mx:
        stems = [stems[int(i * len(stems) / mx)] for i in range(mx)]

    def one(stem):
        return stem, predicted(DC.crs_times((clips / f"{stem}.txt").read_text(encoding="utf-8", errors="replace")))

    picks, used = {}, 0
    with ThreadPoolExecutor(8) as ex:
        for stem, pk in ex.map(one, stems):
            n = 2 * sum(t.count("(p") - t.count("pau(p") for t in re.findall(r"<[^>]*>", (fe_dir / f"{stem}.fe").read_text(errors="replace")))
            if len(pk) != n or not n:
                continue
            a, b, rec = {}, {}, {}
            for s, u in enumerate(pk):
                if u < 0:
                    continue
                pool = members[cls[u]]
                dec = rng.choice(pool, size=min(ND + 1, len(pool)), replace=False)
                dec = [int(x) for x in dec if x != u]
                if not dec:
                    continue
                a[str(s)] = [u] + dec[1:]
                b[str(s)] = dec
                rec[str(s)] = [u, dec[0]]
            (out / "cands" / f"{stem}.json").write_text(json.dumps({"slots": a}))
            (out / "cands_ctl" / f"{stem}.json").write_text(json.dumps({"slots": b}))
            picks[stem] = rec
            used += 1
    (out / "picks.json").write_text(json.dumps(picks))
    print(f"{used} of {len(stems)} clips have a prediction for every half-phone; {sum(len(v) for v in picks.values())} half-phones listed")


if __name__ == "__main__":
    main()
