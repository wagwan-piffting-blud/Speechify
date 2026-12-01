"""Whole-run evidence, with a null that cannot be fooled by the decoder's liking for consecutive units.
The learned selector predicts each clip's units; a predicted RUN (4+ consecutive inventory units = one stretch of a
recording) is scored against the off-air audio as a whole, forced: the decoder only lines it up (place, station
speed, polarity). The same is done for D decoy runs: other stretches of the inventory with the same number of
consecutive units and about the same length. They are just as consecutive, so the score difference is the audio's.
   rank 1 of D+1 = the predicted run fits the audio better than every decoy
Chance puts a run at rank 1 in 1 of D+1 cases; --swap scores each clip against ANOTHER clip's audio to show that.
Per run -> OUT/<stem>.json [{slot0, n, ms, score, decoys[...], rank}]; summary printed.
  MTCUF_DATA=... MTCUF_WAYBACK=CLIPS_DIR [MTCUF_MODE=frame] python run_verify.py GUIDED_DIR FE_DIR OUT_DIR [--clips N] [--decoys 20] [--swap]"""
import json
import os
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, "/home/wags/Documents/mtcuf/tools")
import wb_dense as WD  # noqa: E402
import wb_tile as W  # noqa: E402
from wb_tile import DU, M  # noqa: E402


def arg(name, default):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


# Transcript word times run late: on off-air Tom the surely confirmed runs start a median of 44 ms BEFORE where the
# word times put them (middle half -57 to -27 ms), against a search window of +-60 ms. RUN_SHIFT_MS moves every
# expected start (negative = earlier) so the window sits where the runs are.
SHIFT = int(round(float(os.environ.get("RUN_SHIFT_MS", 0)) * 8))


def expected_starts(stem, fe_dir):
    fw, _ = WD.fe_words(fe_dir / f"{stem}.fe")
    words, phones = W.tg_tiers(stem)
    if SHIFT:
        words = [(w, a + SHIFT / 8000.0, b + SHIFT / 8000.0) for w, a, b in words]
        phones = [(p, a + SHIFT / 8000.0, b + SHIFT / 8000.0) for p, a, b in phones]
    out = {}
    for ci, ch in enumerate(WD.chunks(fw, words)):
        for i, j in ch:
            _, ph, _, p0 = fw[i]
            _, st = WD.word_positions(ph, words[j][1], words[j][2], phones)
            for k, s in enumerate(st):
                out[2 * (p0 + k // 2) + k % 2] = (int(s), ci)
    return out


def force(obs, units, starts):
    """Best score of these units, in this order, around these expected starts (either polarity)."""
    best = None
    for sgn in (1, -1):
        kept = [[int(u)] for u in units]
        wix = [0] * len(units)
        r = (W.decode_frames(obs, starts, wix, W.WK, W.J, kept, sgn) if W.MODE == "frame"
             else W.decode_obs(obs, None, starts, wix, kept=kept, sgn=sgn))
        if r is not None and (best is None or r["score"] > best):
            best = float(r["score"])
    return best


def main():
    guided, fe_dir, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    out.mkdir(parents=True, exist_ok=True)
    D = int(arg("--decoys", 20))
    swap = "--swap" in sys.argv
    picks = json.loads((guided / "picks.json").read_text())
    stems = sorted(picks)
    nmax = int(arg("--clips", 0))
    if nmax:
        stems = [stems[int(i * len(stems) / nmax)] for i in range(nmax)]
    M.lib()
    M.set_threads(4)
    rng = np.random.default_rng(3)
    n_units = len(DU)
    rows_all = []
    for si, stem in enumerate(stems):
        dst = out / f"{stem}.json"
        if dst.exists():
            rows_all += json.loads(dst.read_text())
            continue
        src = stems[(si + 1) % len(stems)] if swap else stem
        x, sr = sf.read(W.WAYBACK / f"{src}.wav", dtype="float32")
        obs = M.bandpass(x if x.ndim == 1 else x.mean(axis=1))
        try:
            exp = expected_starts(stem, fe_dir)
        except (OSError, ValueError):
            continue
        pk = {int(s): u[0] for s, u in picks[stem].items()}
        slots = sorted(s for s in pk if s in exp and exp[s][0] + 4000 < len(obs))
        runs, cur = [], []
        for s in slots:
            if cur and s == cur[-1] + 1 and pk[s] == pk[cur[-1]] + 1 and W.CONTIG[pk[s]] and exp[s][1] == exp[cur[-1]][1] and len(cur) < 40:
                cur.append(s)
            else:
                if len(cur) >= 4:
                    runs.append(cur)
                cur = [s]
        if len(cur) >= 4:
            runs.append(cur)
        rows = []
        for run in runs:
            units = [pk[s] for s in run]
            starts = np.array([exp[s][0] for s in run], np.int64)
            tot = int(DU[units].sum())
            sc = force(obs, units, starts)
            if sc is None:
                continue
            dec = []
            tries = 0
            while len(dec) < D and tries < 4000:
                tries += 1
                u0 = int(rng.integers(1, n_units - len(units) - 1))
                du = np.arange(u0, u0 + len(units))
                if abs(u0 - units[0]) < 200 or not all(W.CONTIG[u] for u in du[1:]) or not 0.8 <= DU[du].sum() / tot <= 1.25:
                    continue
                s2 = force(obs, du.tolist(), starts)
                if s2 is not None:
                    dec.append(s2)
            if len(dec) < D // 2:
                continue
            rows.append({"stem": stem, "slot0": run[0], "n": len(run), "ms": tot / 8.0, "score": sc, "decoys": dec,
                         "rank": 1 + int(sum(d >= sc for d in dec)), "of": len(dec) + 1})
        dst.write_text(json.dumps(rows))
        rows_all += rows
        print(f"{stem}: {len(rows)} runs, {sum(r['rank'] == 1 for r in rows)} at rank 1", flush=True)
    if not rows_all:
        print("no runs scored")
        return
    n = np.array([r["n"] for r in rows_all])
    top = np.array([r["rank"] == 1 for r in rows_all])
    z = np.array([(r["score"] - np.mean(r["decoys"])) / (np.std(r["decoys"]) + 1e-9) for r in rows_all])
    print(f"\n{'WRONG AUDIO (control)' if swap else 'right audio'}, {W.MODE} mode: {len(rows_all)} predicted runs of 4+ units in {len(stems)} clips, "
          f"{int(n.sum())} half-phones; decoys per run {D} (chance of rank 1: {100 / (D + 1):.1f}%)")
    for lo, hi in ((4, 6), (6, 10), (10, 16), (16, 41)):
        m = (n >= lo) & (n < hi)
        if m.any():
            print(f"   runs of {lo}-{hi - 1} units: {int(m.sum()):5d}; better than every decoy {100 * top[m].mean():5.1f}%; score against the decoys, "
                  f"in their standard deviations: median {np.median(z[m]):+.1f}, {100 * np.mean(z[m] >= 3):.0f}% at +3 or more")
    print(f"   all: better than every decoy {100 * top.mean():.1f}% of runs = {100 * n[top].sum() / n.sum():.1f}% of their half-phones")


if __name__ == "__main__":
    main()
