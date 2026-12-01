"""Run labeller, stage 1 (approach 2 of project_mtcuf_offair_improvements): propose runs from the audio alone.
Every inventory stretch whose sounds match consecutive half-phones of the clip is a candidate (tens of thousands
per clip). Scoring each by a forced decode is too slow, so stage 1 ranks them from numbers the decoder's first pass
already has: every pool unit's evidence at every position. Per position that evidence is turned into "how far
above the other units of the same sound" (median / spread over the pool); a candidate's score is the sum over its
best sub-stretch of 4+ units, over the square root of its length.
--recall RUNS_DIR: against the runs run_verify.py confirmed (score 3.35+ decoy standard deviations above its own 20
decoys = 1% false), how often is the confirmed run among each clip's top M candidates? That says whether a short
list from stage 1 is enough to hand to the slow, exact stage 2.
  MTCUF_DATA=... MTCUF_WAYBACK=CLIPS_DIR python run_label.py GUIDED_DIR FE_DIR OUT_DIR [--clips N] [--recall RUNS_DIR] [--evidence frame|unit]"""
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, "/home/wags/Documents/mtcuf/tools")
import wb_dense as WD  # noqa: E402
import wb_tile as W  # noqa: E402
from wb_tile import M  # noqa: E402

# what a position must add (in spreads above its pool) for a stretch to be extended over it. At 1.0 the stretches run
# past the real run's ends: on clean clips list-only labels were right 94.7% inside a run but 70.1% in its first and
# last two units. RUN_COST raises it.
COST = float(os.environ.get("RUN_COST", 1.0))
NMIN = 4


def arg(name, default):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def chunks_of(stem, fe_dir):
    """per chunk: (slots, labels, starts)"""
    fw, _ = WD.fe_words(fe_dir / f"{stem}.fe")
    words, phones = W.tg_tiers(stem)
    out = []
    for ch in WD.chunks(fw, words):
        slots, labels, starts = [], [], []
        for i, j in ch:
            _, ph, _, p0 = fw[i]
            ls, st = WD.word_positions(ph, words[j][1], words[j][2], phones)
            labels += ls
            starts += st
            slots += [2 * (p0 + k // 2) + k % 2 for k in range(len(ls))]
        if labels:
            out.append((slots, labels, np.array(starts, np.int64)))
    return out


def candidates(obs, slots, labels, starts, kind, sign=None):
    """-> (sign, [(score, first slot, first unit, length)]) for one chunk"""
    sgn, sums, pools = W.evidence_sums(obs, labels, starts, sign=sign)
    if any(len(p) == 0 for p in pools):
        return sgn, []
    if kind == "frame":
        sums = W.frame_sums(obs, starts, pools, sgn, W.WK)
    K, U, Z = [], [], []
    for k, (p, s) in enumerate(zip(pools, sums)):
        s = np.asarray(s, np.float64)
        med = np.median(s)
        sd = 1.4826 * np.median(np.abs(s - med)) + 1e-9
        K.append(np.full(len(p), k))
        U.append(p.astype(np.int64))
        Z.append((s - med) / sd)
    K, U, Z = np.concatenate(K), np.concatenate(U), np.concatenate(Z)
    o = np.lexsort((K, U - K))
    K, U, Z = K[o], U[o], Z[o]
    brk = np.r_[True, (np.diff(U - K) != 0) | (np.diff(K) != 1) | ~W.CONTIG[U[1:]] | (np.diff(np.array(slots)[K]) != 1)]
    first = np.flatnonzero(brk)
    last = np.r_[first[1:], len(K)]
    out = []
    for a, b in zip(first, last):
        if b - a < NMIN:
            continue
        v = Z[a:b] - COST
        # best sub-stretch of NMIN+ positions: prefix sums, the lowest prefix at least NMIN back
        c = np.r_[0.0, np.cumsum(v)]
        lo = np.minimum.accumulate(c[:len(c) - NMIN])
        arg_lo = np.array([int(np.argmin(c[:i + 1])) for i in range(len(c) - NMIN)]) if len(c) - NMIN < 64 else None
        gain = c[NMIN:] - lo
        e = int(np.argmax(gain))
        s0 = int(np.argmin(c[:e + 1])) if arg_lo is None else int(arg_lo[e])
        n = e + NMIN - s0
        if gain[e] <= 0:
            continue
        z = float(Z[a + s0:a + s0 + n].sum() / np.sqrt(n))
        out.append((z, int(slots[K[a + s0]]), int(U[a + s0]), n))
    return sgn, out


def main():
    guided, fe_dir, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    out.mkdir(parents=True, exist_ok=True)
    kind = arg("--evidence", "frame")
    picks = json.loads((guided / "picks.json").read_text())
    stems = sorted(picks)
    nc = int(arg("--clips", 0))
    if nc:
        stems = [stems[int(i * len(stems) / nc)] for i in range(nc)]
    M.lib()
    M.set_threads(4)
    for stem in stems:
        dst = out / f"{stem}.json"
        if dst.exists():
            continue
        t0 = time.time()
        # --swap: the whole labeller against ANOTHER clip's audio (the control that sets the pass bar)
        src = stems[(stems.index(stem) + 1) % len(stems)] if "--swap" in sys.argv else stem
        x, _ = sf.read(W.WAYBACK / f"{src}.wav", dtype="float32")
        obs = M.bandpass(x if x.ndim == 1 else x.mean(axis=1))
        cands = []
        for slots, labels, starts in chunks_of(stem, fe_dir):
            if int(starts[-1]) + 4000 >= len(obs):
                continue
            _, c = candidates(obs, slots, labels, starts, kind)
            cands += c
        cands.sort(reverse=True)
        dst.write_text(json.dumps(cands[:5000]))
        print(f"{stem}: {len(cands)} candidates, best score {cands[0][0] if cands else 0:.1f}, {time.time() - t0:.0f} s", flush=True)
    rd = arg("--recall", "")
    if not rd:
        return
    ok = {m: 0 for m in (50, 200, 1000, 5000)}
    tot = 0
    ranks = []
    for stem in stems:
        f = Path(rd) / f"{stem}.json"
        if not f.exists() or not (out / f"{stem}.json").exists():
            continue
        cands = json.loads((out / f"{stem}.json").read_text())
        pk = {int(s): u[0] for s, u in picks[stem].items()}
        for r in json.loads(f.read_text()):
            z = (r["score"] - np.mean(r["decoys"])) / (np.std(r["decoys"]) + 1e-9)
            if z < 3.35:
                continue
            want = {(s, pk[s]) for s in range(r["slot0"], r["slot0"] + r["n"])}
            rank = next((i for i, (_, s0, u0, n) in enumerate(cands)
                         if len(want & {(s0 + j, u0 + j) for j in range(n)}) >= 0.6 * len(want)), None)
            tot += 1
            ranks.append(rank if rank is not None else 10 ** 6)
            for m in ok:
                ok[m] += rank is not None and rank < m
    print(f"\n{kind} evidence: {tot} confirmed runs in {len(stems)} clips; found among a clip's top candidates: "
          + ", ".join(f"top {m}: {100 * v / max(tot, 1):.1f}%" for m, v in ok.items()) + f"; median rank {int(np.median(ranks)) if ranks else -1}")


if __name__ == "__main__":
    main()
