"""Train the plosive frame classifier on the tune split; score held-out.

Scores reported on HELD-OUT only:
  frame P/R/F1 of the post-processed mask vs the realized plan
  time-map deviation at rp50: |t_out_detected(t) - t_out_oracle(t)|, ms
  output-length error vs the oracle plan
The time map is what the walk follows, so it is the number the ear hears as
rhythm. The uniform (no-guard) baseline is the floor the detector must beat.

    python train_detector.py [--limit N] [--iters N] [--leaves N]
"""
import argparse
import json
import pickle
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import soundfile as sf
from sklearn.ensemble import HistGradientBoostingClassifier
from tqdm import tqdm

sys.path.insert(0, str(Path(__file__).parent))
import rfx_features as rf  # noqa: E402

from rfx_paths import WORK, model_path  # noqa: E402,F401

CORPUS = WORK / "corpus"
CACHE = WORK / "featcache"
MODEL = WORK / "detector.pkl"
FACTOR = 2.0


def read_plan(p):
    segs = []
    for line in p.read_text().splitlines():
        s, e, fl, *_ = line.split()
        segs.append((int(s), int(e), int(fl)))
    return segs


def load(sid):
    cp = CACHE / f"{sid}.npz"
    segs = read_plan(CORPUS / f"{sid}.plan")
    if cp.exists():
        z = np.load(cp)
        return sid, z["F"], z["y"], segs, int(z["n"]), int(z["sr"])
    x, sr = sf.read(CORPUS / f"{sid}.wav", dtype="float64")
    F, _ = rf.feature_matrix(x, sr)
    c = rf.frame_centres(len(F), sr)
    y = np.zeros(len(F), dtype=np.int8)
    for s, e, fl in segs:
        if fl:
            y[(c >= s) & (c < e)] = 1
    np.savez(cp, F=F, y=y, n=len(x), sr=sr)
    return sid, F, y, segs, len(x), sr


def runs(mask):
    """[start, end) index pairs of True runs."""
    d = np.diff(np.concatenate([[0], mask.astype(np.int8), [0]]))
    return np.flatnonzero(d == 1), np.flatnonzero(d == -1)


def postprocess(prob, thr_hi, thr_lo, min_fr, gap_fr):
    """Hysteresis (runs >= lo that contain a frame >= hi), close gaps <= gap,
    drop runs shorter than min. Frame-index segments."""
    s, e = runs(prob >= thr_lo)
    if len(s) == 0:
        return s, e
    hi = np.concatenate([[0], np.cumsum(prob >= thr_hi)])
    keep = (hi[e] - hi[s]) > 0
    s, e = s[keep], e[keep]
    if len(s) > 1:
        join = (s[1:] - e[:-1]) <= gap_fr
        starts = np.concatenate([[True], ~join])
        grp = np.cumsum(starts) - 1
        s = s[starts]
        e = np.maximum.reduceat(e, np.flatnonzero(starts))
        del grp
    keep = (e - s) >= min_fr
    return s[keep], e[keep]


def timemap(segs, n, factor):
    xs, ys = [0.0], [0.0]
    pos, out = 0, 0.0
    for s, e, fl in sorted(segs):
        if s > pos:
            out += (s - pos) * factor
            pos = s
            xs.append(pos); ys.append(out)
        if e > pos:
            out += (e - pos) * (1.0 if fl else factor)
            pos = e
            xs.append(pos); ys.append(out)
    if pos < n:
        out += (n - pos) * factor
        xs.append(n); ys.append(out)
    return np.array(xs), np.array(ys)


def file_score(segs_true, segs_det, n, sr):
    """Local tempo errors over 250 ms windows, stop recall counts, length err."""
    ox, oy = timemap(segs_true, n, FACTOR)
    dx, dy = timemap(segs_det, n, FACTOR)
    w, st = int(0.25 * sr), int(0.05 * sr)
    a = np.arange(0, max(n - w, 1), st)
    b = a + w
    do = np.interp(b, ox, oy) - np.interp(a, ox, oy)
    dd = np.interp(b, dx, dy) - np.interp(a, dx, dy)
    local = np.abs(dd - do) / np.maximum(do, 1.0)
    det = np.zeros(n, dtype=bool)
    for s, e, _ in segs_det:
        det[s:e] = True
    hits = total = 0
    i = 0
    while i < len(segs_true):
        if segs_true[i][2]:
            j = i
            while j + 1 < len(segs_true) and segs_true[j + 1][2] \
                    and segs_true[j + 1][0] == segs_true[j][1]:
                j += 1
            s, e = segs_true[i][0], segs_true[j][1]
            total += 1
            hits += int(e > s and det[s:e].mean() >= 0.5)
            i = j + 1
        else:
            i += 1
    return local, hits, total, (dy[-1] - oy[-1]) / oy[-1]


def summarize(rows, extra=None):
    local = np.concatenate([r[0] for r in rows])
    hits = sum(r[1] for r in rows)
    total = sum(r[2] for r in rows)
    le = np.abs(np.array([r[3] for r in rows]))
    out = dict(extra or {})
    out.update({"tempo_err_mean": round(float(local.mean()), 4),
                "tempo_err_p90": round(float(np.percentile(local, 90)), 4),
                "stop_recall": round(hits / max(total, 1), 3),
                "len_err_med": round(float(np.median(le)), 4),
                "len_err_p90": round(float(np.percentile(le, 90)), 4)})
    return out


def score(items, probs, pp):
    tp = fp = fn = 0
    rows = []
    for (sid, F, y, segs, n, sr), prob in zip(items, probs):
        s, e = postprocess(prob, *pp)
        yh = np.zeros(len(y), dtype=bool)
        for a, b in zip(s, e):
            yh[a:b] = True
        yt = y == 1
        tp += int((yh & yt).sum())
        fp += int((yh & ~yt).sum())
        fn += int((~yh & yt).sum())
        hop, win = rf.geometry(sr)
        dsegs = [(int(a) * hop + win // 2, int(b) * hop + win // 2, 1) for a, b in zip(s, e)]
        rows.append(file_score(segs, dsegs, n, sr))
    p = tp / max(tp + fp, 1)
    rc = tp / max(tp + fn, 1)
    return summarize(rows, {"P": round(p, 3), "R": round(rc, 3),
                            "F1": round(2 * p * rc / max(p + rc, 1e-9), 3)})


def baseline(items):
    return summarize([file_score(segs, [], n, sr) for _, _, _, segs, n, sr in items])


def oracle_self(items):
    """The true plan scored against itself: must be exactly zero error."""
    return summarize([file_score(segs, segs, n, sr) for _, _, _, segs, n, sr in items])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--iters", type=int, default=120)
    ap.add_argument("--leaves", type=int, default=15)
    a = ap.parse_args()
    CACHE.mkdir(parents=True, exist_ok=True)
    meta = json.loads((CORPUS / "meta.json").read_text(encoding="utf-8"))
    sids = sorted(meta)
    if a.limit:
        sids = sids[:a.limit]
    t0 = time.time()
    with ProcessPoolExecutor(max_workers=22) as ex:
        items = list(tqdm(ex.map(load, sids, chunksize=4), total=len(sids),
                          desc="features", mininterval=2.0))
    print(f"features {time.time() - t0:.1f}s")
    tune = [it for it in items if meta[it[0]]["split"] == "tune"]
    held = [it for it in items if meta[it[0]]["split"] == "heldout"]
    X = np.concatenate([it[1] for it in tune])
    Y = np.concatenate([it[2] for it in tune])
    print(f"tune {len(tune)} files / {len(Y)} frames, plosive {Y.mean():.2%}; held-out {len(held)}")
    t0 = time.time()
    clf = HistGradientBoostingClassifier(max_iter=a.iters, max_leaf_nodes=a.leaves,
                                         learning_rate=0.15, random_state=0)
    clf.fit(X, Y)
    print(f"fit {time.time() - t0:.1f}s")
    t0 = time.time()
    p_tune = [clf.predict_proba(it[1])[:, 1] for it in tune]
    p_held = [clf.predict_proba(it[1])[:, 1] for it in held]
    best = None
    for thr_hi in (0.4, 0.5, 0.6, 0.7, 0.8):
        for thr_lo in (0.2, 0.3, 0.4, 0.5):
            if thr_lo > thr_hi:
                continue
            for min_fr in (5, 10, 15, 25):
                for gap_fr in (3, 6, 12):
                    pp = (thr_hi, thr_lo, min_fr, gap_fr)
                    s = score(tune, p_tune, pp)
                    if best is None or s["tempo_err_mean"] < best[1]["tempo_err_mean"]:
                        best = (pp, s)
    print(f"grid {time.time() - t0:.1f}s")
    print("ceiling held-out (oracle vs itself):", oracle_self(held))
    print("baseline held-out (uniform, no guard):", baseline(held))
    print("chosen post-process (tune):", best)
    print("HELD-OUT:", score(held, p_held, best[0]))
    with MODEL.open("wb") as f:
        pickle.dump({"clf": clf, "pp": best[0], "names": rf.feature_matrix(np.zeros(8000), 8000)[1]}, f)


if __name__ == "__main__":
    main()
