"""Run labeller, stage 2: the short list scored exactly, each run against decoys at its own place.
Short list per clip = for every position the best PER_POS stage-1 candidates covering it (run_label.py) + the runs
the selector predicts (4+ units). Each is forced through the frame tracker; so are DEC decoy runs (other inventory
stretches, as consecutive and about as long) at the same expected starts. z = (score - decoys' mean) / their spread.
The clip's polarity is settled first on its ten best stage-1 candidates.
-> OUT/<stem>.json [{slot0, unit0, n, score, z, src: "list" | "selector" | "both"}]; run_label_score.py picks runs.
  MTCUF_DATA=... MTCUF_WAYBACK=CLIPS_DIR MTCUF_MODE=frame python run_label2.py GUIDED_DIR FE_DIR STAGE1_DIR OUT_DIR
        [--clips N] [--swap] [--shard I/N] [--per-pos 2] [--decoys 12]"""
import json
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, "/home/wags/Documents/mtcuf/tools")
import wb_tile as W  # noqa: E402
from wb_tile import DU, M  # noqa: E402

from run_label import chunks_of  # noqa: E402
from run_verify import arg, expected_starts  # noqa: E402

# Decoys of random sounds are too easy: ANY stretch with the right sounds scores well above them (known-wrong takes
# lying over a surely confirmed run: z median 2.9, 5% at 8.5+). So the decoys are other takes of the SAME sounds:
# inventory stretches that match the same positions. z then says "this take, not just these sounds".
SAME = "--random-decoys" not in sys.argv


def same_sound(pools, s0, u0, n, rng, want):
    """up to `want` other inventory stretches matching positions s0..s0+n-1 (first units), random order"""
    if any((s0 + j) not in pools for j in range(n)):
        return []
    c = pools[s0]
    for j in range(1, n):
        c = c[np.isin(c + j, pools[s0 + j])]
        if not len(c):
            return []
    c = c[(np.abs(c - u0) >= 200)]
    c = c[[bool(W.CONTIG[u + 1:u + n].all()) for u in c]] if len(c) else c
    return rng.permutation(c)[:want].tolist()


FAILED = [0]


def force(obs, units, starts, sgn):
    # a stretch the tracker cannot take (restored Tom: some units ask for more GPU memory than there is) is skipped
    try:
        r = W.decode_frames(obs, starts, [0] * len(units), W.WK, W.J, [[int(u)] for u in units], sgn)
    except RuntimeError:
        FAILED[0] += 1
        return None
    return None if r is None else float(r["score"])


def main():
    guided, fe_dir, st1, out = (Path(a) for a in sys.argv[1:5])
    out.mkdir(parents=True, exist_ok=True)
    swap = "--swap" in sys.argv
    per_pos, D = int(arg("--per-pos", 2)), int(arg("--decoys", 12))
    picks = json.loads((guided / "picks.json").read_text())
    stems = sorted(picks)
    nc = int(arg("--clips", 0))
    if nc:
        stems = [stems[int(i * len(stems) / nc)] for i in range(nc)]
    si, sn = (int(v) for v in arg("--shard", "0/1").split("/"))
    M.lib()
    M.set_threads(4)
    rng = np.random.default_rng(17 + si)
    n_units = len(DU)
    order = list(enumerate(stems))
    # --reverse: from the end of the list, to help a run already going from the start (finished clips are skipped)
    # --from F: start at fraction F of the list and wrap around
    i0 = int(float(arg("--from", 0)) * len(order))
    order = order[i0:] + order[:i0]
    for k, stem in (reversed(order) if "--reverse" in sys.argv else order):
        dst = out / f"{stem}.json"
        if k % sn != si or dst.exists() or not (st1 / f"{stem}.json").exists():
            continue
        t0 = time.time()
        src = stems[(k + 1) % len(stems)] if swap else stem
        x, _ = sf.read(W.WAYBACK / f"{src}.wav", dtype="float32")
        obs = M.bandpass(x if x.ndim == 1 else x.mean(axis=1))
        try:
            exp = expected_starts(stem, fe_dir)
        except (OSError, ValueError):
            continue
        cands = json.loads((st1 / f"{stem}.json").read_text())
        pools = {}
        if SAME:
            cache = {}
            for slots, labels, _ in chunks_of(stem, fe_dir):
                for s, lab in zip(slots, labels):
                    key = tuple(lab)
                    if key not in cache:
                        cache[key] = np.sort(W.pool(lab).astype(np.int64))
                    pools[s] = cache[key]
        cover, keep = {}, {}
        for i, (_, s0, u0, n) in enumerate(cands):
            for j in range(n):
                lst = cover.setdefault(s0 + j, [])
                if len(lst) < per_pos:
                    lst.append(i)
                    keep[(s0, u0, n)] = "list"
        pk = {int(s): u[0] for s, u in picks[stem].items()}
        cur = []
        for s in sorted(pk) + [None]:
            if s is not None and cur and s == cur[-1] + 1 and pk[s] == pk[cur[-1]] + 1 and W.CONTIG[pk[s]] and s in exp and exp[s][1] == exp[cur[-1]][1] and len(cur) < 40:
                cur.append(s)
                continue
            if len(cur) >= 4:
                key = (cur[0], pk[cur[0]], len(cur))
                keep[key] = "both" if key in keep else "selector"
            cur = [s] if s is not None and s in exp else []
        ok = lambda s0, n: all(s in exp for s in range(s0, s0 + n)) and exp[s0 + n - 1][0] + 4000 < len(obs)  # noqa: E731
        todo = [(key, tag) for key, tag in keep.items() if ok(key[0], key[2])]
        # polarity: the ten best stage-1 candidates, both ways
        vote = 0.0
        for (s0, u0, n), _ in ([t for t in todo if t[1] != "selector"][:10] or todo[:10]):
            st = np.array([exp[s][0] for s in range(s0, s0 + n)], np.int64)
            a, b = force(obs, range(u0, u0 + n), st, 1), force(obs, range(u0, u0 + n), st, -1)
            vote += (a or 0.0) - (b or 0.0)
        sgn = 1 if vote >= 0 else -1
        rows = []
        for (s0, u0, n), tag in todo:
            st = np.array([exp[s][0] for s in range(s0, s0 + n)], np.int64)
            sc = force(obs, range(u0, u0 + n), st, sgn)
            if sc is None:
                continue
            tot = int(DU[u0:u0 + n].sum())
            dec, tries = [], 0
            for d0 in (same_sound(pools, s0, u0, n, rng, D) if SAME else []):
                s2 = force(obs, range(d0, d0 + n), st, sgn)
                if s2 is not None:
                    dec.append(s2)
            n_same = len(dec)
            while len(dec) < D and tries < 2000:
                tries += 1
                d0 = int(rng.integers(1, n_units - n - 1))
                if abs(d0 - u0) < 200 or not W.CONTIG[d0 + 1:d0 + n].all() or not 0.8 <= DU[d0:d0 + n].sum() / tot <= 1.25:
                    continue
                s2 = force(obs, range(d0, d0 + n), st, sgn)
                if s2 is not None:
                    dec.append(s2)
            if len(dec) < D // 2:
                continue
            rows.append({"slot0": s0, "unit0": u0, "n": n, "score": sc, "z": float((sc - np.mean(dec)) / (np.std(dec) + 1e-9)), "src": tag,
                         "same_decoys": n_same, "rank": 1 + int(sum(d >= sc for d in dec)), "of": len(dec) + 1})
        dst.write_text(json.dumps(rows))
        print(f"{stem}: {len(rows)} runs scored ({sum(r['src'] != 'list' for r in rows)} from the selector), polarity {sgn:+d}, {time.time() - t0:.0f} s"
              + (f", {FAILED[0]} forced decodes failed so far" if FAILED[0] else ""), flush=True)


if __name__ == "__main__":
    main()
