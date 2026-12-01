"""Head to head: an alternative run against what the selector chose for the same half-phones, on the same audio.
A correction is rare (the selector is right most of the time), so "the alternative beats decoys" is not enough: at
a 1% false rate per position the false finds are as many as the real corrections (on clean clips, alternatives that
differed from the selector and passed were right only 27-47%). Here both hypotheses are forced through the frame
tracker over exactly the same positions and their scores compared.
Per alternative of LABEL2_DIR (src "list", z >= --min-z, differing from the selector's units on 2+ positions):
   {stem, slot0, n, unit0, z, alt, sel, joins_alt, joins_sel}   (scores with the clip's better polarity)
--key DENSE_DIR prints, per margin, how many alternatives win and how often the winner is the key's unit.
  MTCUF_DATA=... MTCUF_WAYBACK=CLIPS MTCUF_MODE=frame python run_ab.py GUIDED_DIR FE_DIR LABEL2_DIR OUT.json [--swap] [--min-z 3] [--key DENSE_DIR]"""
import json
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, "/home/wags/Documents/mtcuf/tools")
import wb_tile as W  # noqa: E402
from wb_tile import M  # noqa: E402

from run_verify import arg, expected_starts  # noqa: E402


def force(obs, units, starts, sgn):
    try:
        r = W.decode_frames(obs, starts, [0] * len(units), W.WK, W.J, [[int(u)] for u in units], sgn)
    except RuntimeError:
        return None
    return None if r is None else float(r["score"])


def main():
    guided, fe_dir, lab2, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4])
    swap = "--swap" in sys.argv
    zmin = float(arg("--min-z", 3.0))
    picks = json.loads((guided / "picks.json").read_text())
    stems = sorted(p.stem for p in lab2.glob("*.json"))
    rows = json.loads(out.read_text()) if out.exists() else None
    # --shard I/N: only every Nth clip (write to a part file); --merge PART.json ...: join part files into OUT.json
    si, sn = (int(v) for v in arg("--shard", "0/1").split("/"))
    if rows is None and "--merge" in sys.argv:
        rows = [r for p in sys.argv[sys.argv.index("--merge") + 1:] for r in json.loads(Path(p).read_text())]
        out.write_text(json.dumps(rows))
    if rows is None:
        M.lib()
        M.set_threads(4)
        rows = []
        for k, stem in enumerate(stems):
            if k % sn != si:
                continue
            src = stems[(k + 1) % len(stems)] if swap else stem
            x, _ = sf.read(W.WAYBACK / f"{src}.wav", dtype="float32")
            obs = M.bandpass(x if x.ndim == 1 else x.mean(axis=1))
            exp = expected_starts(stem, fe_dir)
            pk = {int(s): u[0] for s, u in picks[stem].items()}
            n0 = len(rows)
            for r in json.loads((lab2 / f"{stem}.json").read_text()):
                if r["src"] != "list" or r["z"] < zmin:
                    continue
                sl = list(range(r["slot0"], r["slot0"] + r["n"]))
                if any(s not in pk or s not in exp for s in sl) or exp[sl[-1]][0] + 4000 >= len(obs):
                    continue
                alt = [r["unit0"] + j for j in range(r["n"])]
                sel = [pk[s] for s in sl]
                if sum(a != b for a, b in zip(alt, sel)) < 2:
                    continue
                st = np.array([exp[s][0] for s in sl], np.int64)
                best = None
                for sgn in (1, -1):
                    a, b = force(obs, alt, st, sgn), force(obs, sel, st, sgn)
                    if a is not None and b is not None and (best is None or a + b > best[0] + best[1]):
                        best = (a, b)
                if best is None:
                    continue
                rows.append({"stem": stem, "slot0": r["slot0"], "n": r["n"], "unit0": r["unit0"], "z": r["z"], "alt": best[0], "sel": best[1],
                             "joins_alt": r["n"] - 1, "joins_sel": int(sum(b == a + 1 and W.CONTIG[b] for a, b in zip(sel, sel[1:])))})
            print(f"{stem}: {len(rows) - n0} head-to-heads", flush=True)
        out.write_text(json.dumps(rows))
    d = np.array([r["alt"] - r["sel"] - W.BETA * (r["joins_alt"] - r["joins_sel"]) for r in rows])
    per = d / np.array([r["n"] for r in rows])
    print(f"\n{'WRONG audio' if swap else 'right audio'}: {len(rows)} head-to-heads in {len(stems)} clips; alternative minus selector, join bonus removed, per unit: "
          f"median {np.median(per):+.2f}, 90/99th percentile {np.percentile(per, 90):+.2f} {np.percentile(per, 99):+.2f}")
    for t in (0.0, 0.25, 0.5, 1.0, 1.5, 2.0):
        print(f"   margin per unit >= {t:.2f}: {int((per >= t).sum())} alternatives win ({100 * np.mean(per >= t):.1f}%), {int(np.array([r['n'] for r in rows])[per >= t].sum())} half-phones")
    kd = arg("--key", "")
    if kd:
        gold = {}
        for t in (0.0, 0.25, 0.5, 1.0, 1.5, 2.0):
            ok = tot = sel_ok = both_wrong = 0
            inner_ok = inner_tot = 0
            for r, p in zip(rows, per):
                if p < t:
                    continue
                if r["stem"] not in gold:
                    gold[r["stem"]] = {2 * q["p"] + q["h"]: q["unit"] for q in json.loads((Path(kd) / f"{r['stem']}.json").read_text())["positions"] if q["conf"] >= 1.0}
                g = gold[r["stem"]]
                pk = picks[r["stem"]]
                for j in range(r["n"]):
                    s = r["slot0"] + j
                    if s not in g or pk[str(s)][0] == r["unit0"] + j:
                        continue
                    tot += 1
                    ok += g[s] == r["unit0"] + j
                    sel_ok += g[s] == pk[str(s)][0]
                    if 1 <= j < r["n"] - 1:
                        inner_tot += 1
                        inner_ok += g[s] == r["unit0"] + j
            print(f"   key, margin >= {t:.2f}: {tot} half-phones where the winner differs from the selector: the key agrees with the alternative {100 * ok / max(tot, 1):.1f}%, "
                  f"with the selector {100 * sel_ok / max(tot, 1):.1f}%; alternative right away from its two end units {100 * inner_ok / max(inner_tot, 1):.1f}% of {inner_tot}")


if __name__ == "__main__":
    main()
