"""How close models sound to 2.1.5 on WARNING text: off-air archive clips that no model trained on are rendered by
each model and set against the real recording, word by word (real_vs_model.py for pitch, rate_cmp.py for lengths and
pauses). The held-out clean clips are forecasts only; this is the same question for the other half of the job.
  S215_VD=VOICE python warn_score.py tom|donna OUT_DIR N NAME=MODEL.s215 [NAME=MODEL.s215 ...] [--types SVR,TOR,...] [--jobs 4]
     clips: FA_DIR (archive/<voice>_r2_fa) minus every clip the archive training sets hold, of the product types given,
     that have vote labels (KNOWN dir), N of them spread evenly over the sorted list. Renders are kept
     (OUT_DIR/NAME/<stem>.wav), so a second run only adds new models.
Columns, per model:
  all words   pitch of each word minus the clip median, model against the real recording: correlation r and slope, for
              the pitch the model ASKED for and for the units it CHOSE
  known words the same for the words whose real units the archive vote knows; next to it the CEILING: those real units'
              own stored pitch against the recording, same words, same measurement. Off-air pitch is noisy: the ceiling
              is what a perfect model would score.
  cuts/word   recording changes per word
  lengths     spread of the word-length ratio around the clip's own overall ratio (median |log|), words 1.3x off, speed
  pauses      the model pauses where real does not / real pauses where the model does not
The last line per pair of models: clips where each one's chosen-pitch r is higher, sign test."""
import json
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from math import comb
from pathlib import Path

import numpy as np

S = Path("/home/wags/ctmp/s2lab")
VOICE = {
    "tom": dict(fa=S / "archive/tom_r2_fa", fe=S / "archive/tom_r2_fe", known=S / "archive/tom_w3a_dense",
                # WARN_TOM_VOICE=DIR: another built Tom voice (its models go with it)
                args=[str(Path(os.environ.get("WARN_TOM_VOICE", S / "restore_b/voice/all")) / f) for f in ("tomnoaa.vin", "tomnoaa16.vdb", "tomnoaa.vcf")],
                map=S / "clip_pitch/tom_w2s/_map.json", floor=60.0, ceil=260.0,
                exclude=[S / "archive/tom_w3as_dense_pool", S / "archive/tom_w3as_dense", S / "archive/tom_w2s_dense", S / "archive/tom_w1s_dense"]),
    "donna": dict(fa=S / "archive/donna_r2_fa", fe=S / "archive/donna_r2_fe", known=S / "vote/donna_r2/labels",
                  args=[str(S / "donna/voice" / f) for f in ("crysmara.vin", "crysmara16.vdb", "crysmara.vcf")],
                  map=S / "clip_pitch/donna_w3as_clean/_map.json", floor=100.0, ceil=400.0,
                  exclude=[S / "archive/donna_w3as_dense_clean", S / "archive/donna_w1_dense"]),
}
SYNTH = "/home/wags/ctmp/spfy_build_chk/src/cli/spfy_synth"
HERE = Path(__file__).parent


def arg(name, default):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def known_words(v, stem, mid):
    """Per front-end word of the archive clip: mean stored pitch of the units the vote knows there, or nan."""
    f = v["known"] / f"{stem}.json"
    if not f.exists():
        return []
    d = json.loads(f.read_text())
    lab = {(q["p"], q["h"]): q["unit"] for q in d["positions"] if q["unit"] >= 0}
    out, p0 = [], 0
    for tok in re.findall(r"<[^>]*>", (v["fe"] / f"{stem}.fe").read_text(encoding="utf-8", errors="replace")):
        ph = re.findall(r"([a-z]+)\(p", tok)
        u = [lab.get((p0 + k, h), -1) for k in range(len(ph)) for h in (0, 1)]
        p0 += len(ph)
        pv = [mid[x] for x in u if x >= 0 and mid[x] > 20]
        out.append(float(np.mean(pv)) if u and sum(x >= 0 for x in u) >= 0.6 * len(u) and len(pv) >= 2 else np.nan)
    return out


def rs(x, y):
    return (float(np.corrcoef(x, y)[0, 1]), float(np.polyfit(x, y, 1)[0])) if len(x) > 3 else (np.nan, np.nan)


def main():
    v = VOICE[sys.argv[1]]
    out, n = Path(sys.argv[2]), int(sys.argv[3])
    # NAME=MODEL.s215[;VAR=VALUE...]: the variables are set for that model's renders (SPFY_S215_WF, SPFY_S215_F0_GAIN)
    models, extra = [], {}
    for a in sys.argv[4:]:
        if "=" in a and not a.startswith("--"):
            name, rest = a.split("=", 1)
            model, *vs = rest.split(";")
            models.append((name, model))
            extra[name] = dict(q.split("=", 1) for q in vs)
    types = arg("--types", "SVR,TOR,SVS,FFW,SMW,SPS,CEM,CDW,SVRs,TORs,FFS,EWW,severe").split(",")
    used = {p.stem for d in v["exclude"] if d.exists() for p in d.glob("*.json")}
    stems = sorted(p.stem for p in v["fa"].glob("*.TextGrid") if p.stem not in used and (v["fa"] / f"{p.stem}.wav").exists()
                   and (v["fa"] / f"{p.stem}.txt").exists() and (v["known"] / f"{p.stem}.json").exists() and any(f"_{t}_" in p.stem for t in types))
    pick = [stems[int(i * len(stems) / n)] for i in range(min(n, len(stems)))]
    print(f"{len(stems)} clips of those types that no model trained on; {len(pick)} taken", flush=True)
    env = {**{k: x for k, x in os.environ.items() if not k.startswith("SPFY_")}, "OMP_NUM_THREADS": "5"}

    def render(job):
        name, model, stem = job
        d = out / name
        if not (d / f"{stem}.words.json").exists():
            subprocess.run([sys.executable, str(HERE / "word_pitch.py"), SYNTH, str(d), str(v["fa"] / f"{stem}.txt"), *v["args"], "--model", model,
                            "--words", "zzz"], capture_output=True, env={**env, **extra[name]})
        return (d / f"{stem}.words.json").exists()

    jobs = [(name, model, stem) for name, model in models for stem in pick]
    with ThreadPoolExecutor(int(arg("--jobs", 4))) as ex:
        ok = list(ex.map(render, jobs))
    print(f"{sum(ok)} of {len(jobs)} renders there", flush=True)
    import rate_cmp as RC
    import real_vs_model as RV
    from rank_fit import Voice
    from tom_choice import VD
    mid = Voice(VD).f0_start.astype(float)
    mp = json.loads(Path(v["map"]).read_text())
    print(f"{'':16} {'':5} {'':6} | all words, asked | all words, chosen | known words: chosen     CEILING   | {'':9} | lengths {'':22} | pauses")
    print(f"{'model':16} {'clips':>5} {'words':>6} | {'r':>7} {'slope':>8} | {'r':>8} {'slope':>8} | {'words':>5} {'r':>5} {'slope':>5}   {'r':>5} {'slope':>5} | {'cuts/word':>9} | "
          f"{'spread':>6} {'1.3x off':>8} {'speed':>6} | {'added':>5} {'lost':>5}")
    per_clip = {}
    for name, _ in models:
        R, A, C, RK, CK, TK, cuts, lsp, spd, padd, plost, nclip, npause = [], [], [], [], [], [], [], [], [], 0, 0, 0, 0
        per_clip[name] = {}
        for stem in pick:
            wj = out / name / f"{stem}.words.json"
            if not wj.exists():
                continue
            table = json.loads(wj.read_text())
            rows, _ = RV.compare(table, v["fa"] / f"{stem}.TextGrid", v["fa"] / f"{stem}.wav", mp, v["floor"], v["ceil"])
            ok_ = [(i, x, r) for i, x, r, _ in rows if np.isfinite(r) and np.isfinite(x["asked"]) and np.isfinite(x["chosen"])]
            if len(ok_) < 15:
                continue
            nclip += 1
            r_ = np.array([r for _, _, r in ok_])
            a_ = np.array([x["asked"] for _, x, _ in ok_])
            c_ = np.array([x["chosen"] for _, x, _ in ok_])
            R.append(r_ - np.median(r_))
            A.append(a_ - np.median(a_))
            C.append(c_ - np.median(c_))
            per_clip[name][stem] = rs(r_, c_)[0]
            kw = known_words(v, stem, mid)
            if len(kw) == len(table):
                k_ = [(r, x["chosen"], kw[i]) for i, x, r in ok_ if np.isfinite(kw[i])]
                if len(k_) >= 5:
                    q = np.array(k_)
                    q = q - np.median(q, axis=0)
                    RK.append(q[:, 0])
                    CK.append(q[:, 1])
                    TK.append(q[:, 2])
            cuts += [x["cuts"] + x["cut_before"] for _, x, _ in ok_]
            lr = RC.compare(str(out / name / f"{stem}.wav"), (v["fa"] / f"{stem}.txt").read_text(), v["fa"] / f"{stem}.TextGrid")
            if len(lr) >= 15:
                q = np.log(np.array([x[1] / max(x[2], 0.02) for x in lr]))
                spd.append(float(np.exp(np.median(q))))
                lsp.append(q - np.median(q))
                pm = [(x[3], x[4]) for x in lr if np.isfinite(x[4])]
                padd += sum(a > 0.12 and b < 0.06 for a, b in pm)
                plost += sum(b > 0.12 and a < 0.06 for a, b in pm)
                npause += sum(b > 0.12 for _, b in pm)
        if not R:
            print(f"{name:16} nothing to score")
            continue
        R, A, C, lsp = np.concatenate(R), np.concatenate(A), np.concatenate(C), np.concatenate(lsp) if lsp else np.zeros(1)
        RK, CK, TK = (np.concatenate(x) if x else np.zeros(0) for x in (RK, CK, TK))
        (ra, sa), (rc, sc), (rk, sk), (rt, st) = rs(R, A), rs(R, C), rs(RK, CK), rs(RK, TK)
        print(f"{name:16} {nclip:5d} {len(R):6d} | {ra:7.2f} {sa:8.2f} | {rc:8.2f} {sc:8.2f} | {len(RK):5d} {rk:5.2f} {sk:5.2f}   {rt:5.2f} {st:5.2f} | {np.mean(cuts):9.2f} | "
              f"{np.median(np.abs(lsp)):6.3f} {100 * np.mean(np.abs(lsp) >= np.log(1.3)):7.1f}% {np.median(spd) if spd else float('nan'):6.2f} | "
              f"{padd:5d} {plost:5d} (of {npause})", flush=True)
    names = [m for m, _ in models if per_clip.get(m)]
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            both = [s for s in per_clip[a] if s in per_clip[b] and np.isfinite(per_clip[a][s]) and np.isfinite(per_clip[b][s])]
            wa, wb = sum(per_clip[a][s] > per_clip[b][s] for s in both), sum(per_clip[b][s] > per_clip[a][s] for s in both)
            k, m = max(wa, wb), wa + wb
            p = min(1.0, 2 * sum(comb(m, j) for j in range(k, m + 1)) / 2 ** m) if m else 1.0
            print(f"chosen pitch follows the real one better, clip by clip: {a} in {wa} clips, {b} in {wb} (sign test p = {p:.3f})")


if __name__ == "__main__":
    main()
