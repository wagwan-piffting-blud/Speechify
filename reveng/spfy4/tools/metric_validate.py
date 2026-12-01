"""Does unit agreement with S4 actually predict SOUNDING closer to S4?

We have spent weeks treating per-chunk unit agreement (23.7% of a 93.8%
ceiling) as the quantity to maximise. Nobody has checked whether moving it
moves the thing we actually care about. If it does not, the metric is a
distraction and the last several weeks of optimisation targeted the wrong
number.

DESIGN -- the confound is handled by pairing, not by hoping.
`reference_s3_vs_s4_measurement_deadends` established that clean-vs-offair is
separable at 1.000, so ANY absolute acoustic comparison between our render
and an off-air S4 reference is confounded by the channel. But the channel for
a GIVEN reference chunk is a constant. So we render the SAME chunk under
several conditions that produce DIFFERENT unit choices, and ask a within-chunk
question: as agreement with S4 rises, does acoustic distance to that same
reference fall? Content and channel both cancel.

CONTROLS, both mandatory:
  C1 instrument validation -- distance(render_i, ref_i) must be clearly less
     than distance(render_i, ref_j). If the acoustic measure cannot tell
     matching content from unrelated content, it cannot tell anything and the
     whole test is void.
  C2 null -- shuffle the condition labels within each chunk and re-run the
     correlation. Real must beat it.

Acoustic distance: MFCC (own implementation, librosa is banned on this host)
with cepstral mean+variance normalisation to suppress the channel, aligned by
DTW, scored as mean frame distance.

    /home/wags/.venvs/speechify/bin/python metric_validate.py
"""
import argparse
import json
import os
import random
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy import signal
from scipy.fftpack import dct

try:
    from tqdm import tqdm
except ImportError:
    def tqdm(it, **kw):
        return it

sys.path.insert(0, str(Path(__file__).parent))
import sweep_conditions as sc
import vcf_variant as vv

OUTDIR = Path(r"/home/wags/ctmp/metric_validate")
SR = 8000
NFFT, HOP, WIN, NMEL, NCEP = 256, 80, 200, 26, 13

# Conditions chosen only to MOVE unit selection; the point is spread in
# agreement, not that any of them is good.
WEIGHTS = ["0.05", "0.2", "0.5", "1.0", "2.0", "4.0"]


def mel_fb(nmel, nfft, sr):
    def hz2mel(f):
        return 2595.0 * np.log10(1.0 + f / 700.0)

    def mel2hz(m):
        return 700.0 * (10.0 ** (m / 2595.0) - 1.0)
    lo, hi = hz2mel(50.0), hz2mel(sr / 2.0)
    pts = mel2hz(np.linspace(lo, hi, nmel + 2))
    bins = np.floor((nfft + 1) * pts / sr).astype(int)
    fb = np.zeros((nmel, nfft // 2 + 1))
    for i in range(nmel):
        a, b, c = bins[i], bins[i + 1], bins[i + 2]
        if b == a:
            b = a + 1
        if c == b:
            c = b + 1
        for k in range(a, min(b, fb.shape[1])):
            fb[i, k] = (k - a) / (b - a)
        for k in range(b, min(c, fb.shape[1])):
            fb[i, k] = (c - k) / (c - b)
    return fb


FB = mel_fb(NMEL, NFFT, SR)


def mfcc(x):
    if len(x) < WIN:
        return None
    nfr = 1 + (len(x) - WIN) // HOP
    w = np.hamming(WIN)
    frames = np.stack([x[i * HOP:i * HOP + WIN] * w for i in range(nfr)])
    mag = np.abs(np.fft.rfft(frames, NFFT)) ** 2
    e = np.maximum(mag @ FB.T, 1e-10)
    c = dct(np.log(e), type=2, axis=1, norm="ortho")[:, 1:NCEP]
    # CMVN: kills the convolutional channel, which is the whole point
    c = (c - c.mean(0)) / (c.std(0) + 1e-8)
    return c


def dtw_dist(a, b):
    if a is None or b is None or len(a) < 3 or len(b) < 3:
        return None
    d = np.sqrt(((a[:, None, :] - b[None, :, :]) ** 2).sum(-1))
    n, m = d.shape
    acc = np.full((n + 1, m + 1), np.inf)
    acc[0, 0] = 0.0
    for i in range(1, n + 1):
        prev, cur = acc[i - 1], acc[i]
        di = d[i - 1]
        for j in range(1, m + 1):
            cur[j] = di[j - 1] + min(prev[j], cur[j - 1], prev[j - 1])
    return acc[n, m] / (n + m)


def render(a):
    i, ci, text, vcf = a
    out = OUTDIR / f"c{i}_w{ci}.wav"
    env = os.environ.copy()
    for k in [k for k in env if k.startswith("SPFY_")]:
        env.pop(k, None)
    env["SPFY_PATH_DUMP"] = "1"
    r = subprocess.run([sc.EXE, str(sc.TOM / "tom.vin"),
                        str(sc.TOM / "tom8.vdb"), str(vcf), text, str(out)],
                       capture_output=True, text=True, env=env, check=False,
                       timeout=600)
    uids = []
    for line in r.stderr.splitlines():
        if '"path_dump"' in line:
            try:
                uids.extend(json.loads(line)["uids"])
            except ValueError:
                pass
    return set(u for u in uids if u >= 0), out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=12)
    args = ap.parse_args()
    OUTDIR.mkdir(parents=True, exist_ok=True)

    s4 = {int(k): set(v) for k, v in
          json.loads(Path(sc.CACHE).read_text())["by_chunk"].items()}
    jobs = sc.build_jobs()
    print(f"{len(jobs)} chunks, S4 units in {len(s4)}", flush=True)

    vcfs = []
    Path(sc.VAR_DIR).mkdir(parents=True, exist_ok=True)
    for w in WEIGHTS:
        vcfs.append(sc.TOM / "tom.vcf" if w == "0.2" else
                    vv.write_variant(sc.TOM / "tom.vcf",
                                     Path(sc.VAR_DIR) / f"mv_{w}.vcf",
                                     {"ABS_F0_WEIGHT": w}))

    tasks = [(i, ci, jobs[i][3], vcfs[ci])
             for i in range(len(jobs)) for ci in range(len(WEIGHTS))]
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        res = list(tqdm(ex.map(render, tasks), total=len(tasks),
                        desc="render", unit="job", leave=False))

    # reference MFCCs, one per chunk
    refs, refmf = {}, {}
    for i, (_lab, wav, grp, _t) in enumerate(jobs):
        if wav not in refs:
            refs[wav] = sc.load8(wav)
        x = refs[wav]
        lo, hi = int(grp[0]["start"] * SR), int(grp[-1]["end"] * SR)
        refmf[i] = mfcc(x[lo:min(hi, len(x))])

    rows = []
    for (i, ci, _t, _v), (uids, out) in zip(tasks, res):
        s = s4.get(i)
        if not s or refmf.get(i) is None or not out.exists():
            continue
        agree = len(s & uids) / len(s)
        d = dtw_dist(mfcc(sc.load8(out)), refmf[i])
        if d is not None:
            rows.append({"chunk": i, "cond": ci, "agree": agree, "dist": d})
    print(f"scored {len(rows)} (chunk, condition) pairs\n")

    # ---- C1: can the measure tell matching content from unrelated? -----
    rng = random.Random(20260805)
    base = [r for r in rows if r["cond"] == 1]
    ok = mis = 0
    for r in base:
        others = [q for q in refmf if q != r["chunk"] and refmf[q] is not None]
        if not others:
            continue
        j = rng.choice(others)
        w = OUTDIR / f"c{r['chunk']}_w1.wav"
        dj = dtw_dist(mfcc(sc.load8(w)), refmf[j])
        if dj is None:
            continue
        ok += 1
        if r["dist"] < dj:
            mis += 1
    print("C1 INSTRUMENT VALIDATION")
    print(f"   own reference closer than an unrelated one: "
          f"{mis}/{ok} = {100.0*mis/max(1,ok):.1f}%  (chance 50%)")
    if ok and mis / ok < 0.65:
        print("   -> the acoustic measure cannot distinguish content.")
        print("      TEST IS VOID; do not read anything into C2/main.")
        return 1
    print("   -> measure is discriminative; proceed.\n")

    # ---- main: within-chunk, does agreement track distance? ------------
    def spearman(xs, ys):
        n = len(xs)
        if n < 3:
            return None
        rx = np.argsort(np.argsort(xs)).astype(float)
        ry = np.argsort(np.argsort(ys)).astype(float)
        rx -= rx.mean()
        ry -= ry.mean()
        den = np.sqrt((rx ** 2).sum() * (ry ** 2).sum())
        return float((rx * ry).sum() / den) if den else None

    byc = {}
    for r in rows:
        byc.setdefault(r["chunk"], []).append(r)
    rs, nulls = [], []
    for c, v in byc.items():
        if len(v) < 4 or len({x["agree"] for x in v}) < 2:
            continue
        a = [x["agree"] for x in v]
        d = [x["dist"] for x in v]
        s = spearman(a, d)
        if s is not None:
            rs.append(s)
            sh = d[:]
            rng.shuffle(sh)
            nulls.append(spearman(a, sh))
    rs = [x for x in rs if x is not None]
    nulls = [x for x in nulls if x is not None]
    print("MAIN TEST  (negative rho = more agreement -> less distance = GOOD)")
    print(f"   chunks with usable spread: {len(rs)}")
    if rs:
        neg = sum(1 for x in rs if x < 0)
        print(f"   mean Spearman rho : {np.mean(rs):+.4f}")
        print(f"   median rho        : {np.median(rs):+.4f}")
        print(f"   chunks with rho<0 : {neg}/{len(rs)} "
              f"({100.0*neg/len(rs):.1f}%)   [50% = no relationship]")
        print(f"   C2 null mean rho  : {np.mean(nulls):+.4f}")
        from scipy import stats
        t = stats.wilcoxon(rs) if len(rs) > 5 else None
        if t is not None:
            print(f"   Wilcoxon vs 0     : p = {t.pvalue:.4g}")
        print()
        if np.mean(rs) < -0.15 and neg / len(rs) > 0.6:
            print("   VERDICT: agreement DOES track acoustic closeness. The")
            print("            metric is worth optimising.")
        elif abs(np.mean(rs)) < 0.15:
            print("   VERDICT: NO relationship. Unit agreement does not")
            print("            predict acoustic closeness to S4 -- the metric")
            print("            is a poor proxy for the actual goal.")
        else:
            print("   VERDICT: relationship runs the WRONG way -- higher")
            print("            agreement goes with GREATER distance.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
