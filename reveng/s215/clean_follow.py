"""On the clean held-out clips, where 2.1.5's own units are known exactly: does the pitch a model ASKS for, and the
pitch of the units it CHOOSES, follow 2.1.5's pitch from word to word? Each clip's text is rendered by the engine
(word_pitch.py), its words matched to the clip's labelled words; a word counts when all its half-phones are labelled.
  S215_VD=VOICE python clean_follow.py OUT_DIR N A,B,C DENSE FE_DIR TEXT_DIR VIN VDB VCF NAME=MODEL.s215 [...]
     A,B,C = S215_SPLIT; the N clips are the first N of the test part of the shuffled list.
Per model: word pitch minus the clip median against 2.1.5's (stored steps): r and slope for asked and chosen; words
4+ steps under / over 2.1.5; the same at the word's last voiced unit; whole words played with 2.1.5's exact units."""
import json
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np

from rank_fit import Voice
from tom_choice import VD

SYNTH = "/home/wags/ctmp/spfy_build_chk/src/cli/spfy_synth"
HERE = Path(__file__).parent


def main():
    out, n = Path(sys.argv[1]), int(sys.argv[2])
    a, b, c = (int(x) for x in sys.argv[3].split(","))
    dense, fe, txt = Path(sys.argv[4]), Path(sys.argv[5]), Path(sys.argv[6])
    vargs = sys.argv[7:10]
    # NAME=MODEL.s215[;VAR=VALUE...]: the variables are set for that model's renders (SPFY_S215_WF, SPFY_S215_F0_GAIN)
    models, extra = [], {}
    for x in sys.argv[10:]:
        name, rest = x.split("=", 1)
        model, *vs = rest.split(";")
        models.append((name, model))
        extra[name] = dict(q.split("=", 1) for q in vs)
    stems = sorted(p.stem for p in dense.glob("*.json") if (fe / f"{p.stem}.fe").exists())
    stems = [s for s in np.random.default_rng(1).permutation(stems).tolist()[b:c] if (txt / f"{s}.txt").exists()][:n]
    env = {**{k: x for k, x in os.environ.items() if not k.startswith("SPFY_")}, "OMP_NUM_THREADS": "5"}

    def render(job):
        name, model, stem = job
        if not (out / name / f"{stem}.words.json").exists():
            subprocess.run([sys.executable, str(HERE / "word_pitch.py"), SYNTH, str(out / name), str(txt / f"{stem}.txt"), *vargs, "--model", model, "--words", "zzz"],
                           capture_output=True, env={**env, **extra[name]})
        return (out / name / f"{stem}.words.json").exists()

    with ThreadPoolExecutor(4) as ex:
        ok = list(ex.map(render, [(name, model, s) for name, model in models for s in stems]))
    print(f"{len(stems)} held-out clips; {sum(ok)} of {len(ok)} renders there", flush=True)
    vo = Voice(VD)
    mid = vo.f0_start.astype(float)
    print(f"{'model':16} {'words':>6} | asked: {'r':>5} {'slope':>5} | chosen: {'r':>5} {'slope':>5} {'4+ low':>7} {'4+ high':>7} | word end: {'4+ low':>7} {'4+ high':>7} | {'exact words':>11}")
    for name, _ in models:
        G, A, C, GE, CE, same = [], [], [], [], [], []
        for stem in stems:
            wj = out / name / f"{stem}.words.json"
            if not wj.exists():
                continue
            table = json.loads(wj.read_text())
            d = json.loads((dense / f"{stem}.json").read_text())
            lab = {(q["p"], q["h"]): q["unit"] for q in d["positions"] if q["unit"] >= 0 and q["conf"] >= 1.0}
            gw, p0 = [], 0
            for tok in re.findall(r"<[^>]*>", (fe / f"{stem}.fe").read_text(encoding="utf-8", errors="replace")):
                ph = re.findall(r"([a-z]+)\(p", tok)
                gw.append((re.sub(r"[^a-z0-9']", "", tok[1:].split()[0].lower()), ph, [lab.get((p0 + k, h), -1) for k in range(len(ph)) for h in (0, 1)]))
                p0 += len(ph)
            sm = SequenceMatcher(None, [re.sub(r"[^a-z0-9']", "", x["w"]) for x in table], [w for w, _, _ in gw], autojunk=False)
            g_, a_, c_, ge, ce = [], [], [], [], []
            for blk in sm.get_matching_blocks():
                for k in range(blk.size):
                    x, (_, ph, g) = table[blk.a + k], gw[blk.b + k]
                    gp = [mid[u] for u in g if u >= 0 and mid[u] > 20]
                    if x["ph"] != ph or any(u < 0 for u in g) or len(gp) < 2 or not np.isfinite(x["asked"]) or not np.isfinite(x["chosen"]):
                        continue
                    g_.append(np.mean(gp))
                    a_.append(x["asked"])
                    c_.append(x["chosen"])
                    ge.append(gp[-1])
                    ce.append(x["chosen_end"])
                    same.append(g == x["units"])
            if len(g_) < 8:
                continue
            g_, a_, c_ = np.array(g_), np.array(a_), np.array(c_)
            G.append(g_ - np.median(g_))
            A.append(a_ - np.median(a_))
            C.append(c_ - np.median(c_))
            GE.append(np.array(ge) - np.median(g_))
            CE.append(np.array(ce) - np.median(c_))
        G, A, C, GE, CE = (np.concatenate(x) for x in (G, A, C, GE, CE))
        print(f"{name:16} {len(G):6d} |        {np.corrcoef(G, A)[0, 1]:5.2f} {np.polyfit(G, A, 1)[0]:5.2f} |         {np.corrcoef(G, C)[0, 1]:5.2f} {np.polyfit(G, C, 1)[0]:5.2f} "
              f"{100 * np.mean(C - G <= -4):6.1f}% {100 * np.mean(C - G >= 4):6.1f}% |           {100 * np.mean(CE - GE <= -4):6.1f}% {100 * np.mean(CE - GE >= 4):6.1f}% | "
              f"{100 * np.mean(same):10.1f}%", flush=True)


if __name__ == "__main__":
    main()
