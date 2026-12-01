"""2.1.5's pitch measured from its own audio, for EVERY half-phone of every clean clip, labelled or not.
The learned targets so far only learn where the decode knows 2.1.5's unit. Stretches it can never label (audio the
retail voice lacks, e.g. the "-tended f-" of "the extended forecast") teach them nothing, and they guess there.
Times: a confident half-phone has the decode's own start and its unit's length; a stretch of unlabelled half-phones
between two confident ones (same chunk) is split in proportion to 3.0.5's duration targets.
Per clip -> OUT/<stem>.npy, float32 (2 * n_phones, 6): pitch Hz at start / middle / end (0 = unvoiced there),
voiced share of the frames, length in s, timed (1 = the half-phone has a time span).
Then the map from Hz to the voice's stored pitch units is fitted on the confident half-phones (clip Hz against the
stored middle pitch of the unit played) -> OUT/_map.json {"a":, "b":}: stored = a + b * ln(Hz).
  source tom_env.sh; MTCUF_DATA=/home/wags/Documents/mtcuf/data python clip_pitch.py [--procs 22]"""
import json
import os
import sys
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import parselmouth

sys.path.insert(0, "/home/wags/Documents/mtcuf")
from mtcuf import voicedb  # noqa: E402

from rank_fit import Voice  # noqa: E402
from tom_choice import DENSE, FE, VD, arg  # noqa: E402

WAV = Path(os.environ.get("S215_CLIPS", "/mnt/d/__crs/wayback_by_speaker/tom"))
TG = Path(os.environ.get("S215_TG", "/home/wags/ctmp/s2lab/tgt/tom"))
OUT = Path(arg("--out", "/home/wags/ctmp/s2lab/clip_pitch/tom"))
VO = Voice(VD)
DU = voicedb.units()[1]


def third(f, lo, hi):
    v = f[lo:hi]
    v = v[v > 0]
    return float(np.median(v)) if len(v) else 0.0


def one(stem):
    d = json.loads((DENSE / f"{stem}.json").read_text())
    n = 2 * d["n_phones"]
    tgp = TG / f"{stem}.npy"
    wav = WAV / f"{stem}.wav"
    if not tgp.exists() or not wav.exists():
        return stem, []
    tg = np.load(tgp)
    if len(tg) != n:
        return stem, []
    w = np.where(np.isnan(tg[:, 0]) | (tg[:, 0] <= 0), 80.0, tg[:, 0])
    pos = {2 * q["p"] + q["h"]: q for q in d["positions"]}
    a, b = np.full(n, -1.0), np.full(n, -1.0)
    sure = sorted(s for s, q in pos.items() if q["conf"] >= 1.0 and 0 <= q["unit"] < VO.n and s < n)
    for s in sure:
        q = pos[s]
        a[s] = q["start"] / 8000.0
        b[s] = (q["start"] + DU[q["unit"]] * q.get("rho", d.get("rho", 1.0))) / 8000.0
    for s, t in zip(sure[:-1], sure[1:]):
        if t == s + 1 or pos[s]["chunk"] != pos[t]["chunk"]:
            continue
        span = a[t] - b[s]
        tot = w[s + 1:t].sum()
        # a stretch far longer or shorter than the text needs is a pause or a decode slip, not speech to measure
        if span <= 0 or not 0.4 <= span / (tot * 0.0005) <= 2.5:
            continue
        edges = b[s] + span * np.r_[0.0, np.cumsum(w[s + 1:t]) / tot]
        a[s + 1:t], b[s + 1:t] = edges[:-1], edges[1:]
    snd = parselmouth.Sound(str(wav))
    pt = snd.to_pitch_ac(time_step=0.004, pitch_floor=60, pitch_ceiling=320)
    f0, tt = pt.selected_array["frequency"], pt.xs()
    out = np.zeros((n, 6), np.float32)
    pairs = []
    for s in range(n):
        if a[s] < 0 or b[s] <= a[s]:
            continue
        lo, hi = np.searchsorted(tt, [a[s], b[s]])
        if hi - lo < 2:
            continue
        k = max((hi - lo) // 3, 1)
        f = f0[lo:hi]
        out[s] = (third(f0, lo, lo + k), third(f0, lo + k, hi - k) or third(f0, lo, hi), third(f0, hi - k, hi), float((f > 0).mean()), b[s] - a[s], 1.0)
        q = pos.get(s)
        if q and q["conf"] >= 1.0 and VO.f0_mid[q["unit"]] > 20 and out[s, 1] > 0 and out[s, 3] >= 0.8:
            pairs.append((float(VO.f0_mid[q["unit"]]), float(out[s, 1])))
    np.save(OUT / f"{stem}.npy", out)
    return stem, pairs


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    stems = sorted(p.stem for p in DENSE.glob("*.json") if (FE / f"{p.stem}.fe").exists())
    pairs, done = [], 0
    with Pool(int(arg("--procs", 22))) as pool:
        for stem, pr in pool.imap_unordered(one, stems, chunksize=4):
            pairs += pr
            done += 1
            if done % 200 == 0:
                print(f"{done} / {len(stems)} clips", flush=True)
    P = np.array(pairs)
    x, y = np.log(P[:, 1]), P[:, 0]
    keep = np.ones(len(x), bool)
    for _ in range(3):
        bb, aa = np.polyfit(x[keep], y[keep], 1)
        r = y - (aa + bb * x)
        keep = np.abs(r) < 3 * np.std(r[keep])
    (OUT / "_map.json").write_text(json.dumps({"a": float(aa), "b": float(bb)}))
    q = np.percentile(np.abs(r), [50, 80, 90, 95])
    print(f"{len(P)} confident voiced half-phones: stored pitch = {aa:.2f} + {bb:.2f} * ln(Hz); one stored step = {1200 / bb * np.log2(np.e) / 100:.2f} semitones")
    print(f"   |stored - mapped clip pitch| in stored steps at 50/80/90/95%: {q[0]:.1f} {q[1]:.1f} {q[2]:.1f} {q[3]:.1f}; kept for the fit {100 * keep.mean():.1f}%")
    tot = lab = 0
    for stem in stems[:200]:
        f = OUT / f"{stem}.npy"
        if f.exists():
            o = np.load(f)
            tot += len(o)
            lab += int(o[:, 5].sum())
    print(f"half-phones with a time span (first 200 clips): {100 * lab / max(tot, 1):.1f}% (confident alone: 61.8%)")


if __name__ == "__main__":
    main()
