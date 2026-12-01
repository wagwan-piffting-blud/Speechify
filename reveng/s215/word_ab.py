"""Head-to-head on ONE recording: which of several unit sequences for a word does the audio bear out? For a clean
(or nearly clean) recording of a phrase the ear knows. The stretch decoded is the word with its two neighbours
(their units left to the decoder); the word itself is forced to each candidate sequence in turn, and the path
scores are compared. Also printed: the free decode of the stretch, and where each candidate unit stands in the
first-pass ranking of all units of its sound.
  S215_VD=VOICE MTCUF_DATA=... MTCUF_WAYBACK=FA_DIR MTCUF_MODE=frame [RUN_SHIFT_MS=-36]
  python word_ab.py FE_DIR STEM WORD NAME=u,u,... [NAME=u,u,...]     ("-" in a sequence = left free at that half-phone)"""
import os
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, "/home/wags/Documents/mtcuf/tools")
import wb_dense as WD  # noqa: E402
import wb_tile as W  # noqa: E402
from wb_tile import M  # noqa: E402

SHIFT = float(os.environ.get("RUN_SHIFT_MS", 0)) / 1000.0


def main():
    fe_dir, stem, word = Path(sys.argv[1]), sys.argv[2], sys.argv[3].lower()
    args = sys.argv[4:sys.argv.index("--alt")] if "--alt" in sys.argv else sys.argv[4:]
    cands = [(a.split("=", 1)[0], a.split("=", 1)[1].split(",")) for a in args]
    fw, _ = WD.fe_words(fe_dir / f"{stem}.fe")
    words, _ = W.tg_tiers(stem)
    f2g = {a: b for ch in WD.chunks(fw, words) for a, b in ch}
    i = next(k for k, x in enumerate(fw) if x[0] == word and k in f2g)
    span = [k for k in (i - 1, i, i + 1) if k in f2g and 0 <= k < len(fw) and (k == i or not fw[max(k, i)][2])]
    x, _ = sf.read(W.WAYBACK / f"{stem}.wav", dtype="float32")
    obs = M.bandpass(x if x.ndim == 1 else x.mean(axis=1))
    M.lib()
    M.set_threads(8)
    # --alt ix=ih,ax: at the word's half-phones of that sound, units of the other sounds may be played too (2.1.5's
    # front end did not always write the sound the 3.0.5 one writes)
    alt = {}
    if "--alt" in sys.argv:
        for a in sys.argv[sys.argv.index("--alt") + 1].split(";"):
            alt[a.split("=")[0]] = a.split("=")[1].split(",")
    labels, starts, at = [], [], None
    for k in span:
        lb, st = WD.word_positions(fw[k][1], words[f2g[k]][1] + SHIFT, words[f2g[k]][2] + SHIFT, [])
        if k == i:
            at = len(labels)
            lb = [l_ + [x for x in alt.get(fw[k][1][q // 2], []) if x not in l_] for q, l_ in enumerate(lb)]
        labels += lb
        starts += st
    n = 2 * len(fw[i][1])
    starts = np.asarray(starts, np.int64)
    sgn, sums, pools = W.evidence_sums(obs, labels, starts)
    kept = W.prune(pools, sums)
    free = W.decode_obs(obs, labels, starts, [0] * len(labels), kept=kept, sgn=sgn)
    print(f"{stem}: '{' '.join(fw[k][0] for k in span)}', word '{word}' = {' '.join(fw[i][1])} ({n} half-phones)")
    print("   free decode of the word:   " + " ".join(str(p["unit"]) for p in free["positions"][at:at + n]) + f"   (path score {free['score']:.1f})")
    res = []
    for name, seq in cands:
        if len(seq) != n:
            print(f"   {name}: {len(seq)} units given, the word has {n} half-phones")
            continue
        kc = [list(k_) for k_ in kept]
        ranks = []
        for h, u in enumerate(seq):
            if u == "-":
                ranks.append("free")
                continue
            u = int(u)
            kc[at + h] = [u]
            p = pools[at + h]
            hit = np.flatnonzero(p == u)
            ranks.append(f"{int((sums[at + h] > sums[at + h][hit[0]]).sum()) + 1}" if len(hit) else "not this sound")
        try:
            r = W.decode_obs(obs, labels, starts, [0] * len(labels), kept=kc, sgn=sgn)
        except RuntimeError:
            r = None
        sc = r["score"] if r else float("nan")
        res.append((name, sc))
        print(f"   forced {name:10s} path score {sc:9.1f}  ({sc - free['score']:+8.1f} against the free decode)   first-pass rank of each unit among its sound's units: {' '.join(ranks)}")
    if len(res) > 1:
        best = max(res, key=lambda t: t[1])
        print(f"   best supported by this recording: {best[0]}" + "".join(f"; over {nm} by {best[1] - sc:.1f}" for nm, sc in res if nm != best[0]))


if __name__ == "__main__":
    main()
