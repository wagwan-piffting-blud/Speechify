"""bass_fit on clean Speechify Tom, synthetic bass cuts, and real RealSpeak/ScanSoft Tom.

  lag   share of full-band resync decisions reproduced (lag_decisions replay)
  det   detector stop mask vs the one on full-band x: Jaccard, and stop-time ratio
Arms: none = search/detect on the input as is; fit = on bass_fit.analysis(input).
"""
import json
import pickle
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly, sosfilt

sys.path.insert(0, str(Path(__file__).parent))
import bass_fit as bf  # noqa: E402
import rfx_features as rf  # noqa: E402
import train_detector as td  # noqa: E402
from lag_bass import CORPUS, DEGR  # noqa: E402
from lag_decisions import STRIDE, find_lag, resyncs  # noqa: E402

from rfx_paths import TESTER, WORK, model_path  # noqa: E402

REF = WORK / "tom_bands.npy"
VOICES = WORK / "voices"


def ref_bands():
    if REF.exists():
        return np.load(REF)
    meta = json.loads((CORPUS / "meta.json").read_text(encoding="utf-8"))
    acc, n, f = 0.0, 0, None
    for sid in sorted(meta):
        if meta[sid]["split"] != "tune":
            continue
        x, sr = sf.read(CORPUS / f"{sid}.wav", dtype="float64")
        f, p = bf.speech_ltas(x, sr)
        if f is not None:
            acc, n = acc + p, n + 1
    b = bf.band_db(f, acc / n)
    np.save(REF, b)
    return b


def stop_mask(x, sr, mdl):
    F, _ = rf.feature_matrix(x, sr)
    s, e = td.postprocess(mdl["clf"].predict_proba(F)[:, 1], *mdl["pp"])
    m = np.zeros(len(F), bool)
    for a, b in zip(s, e):
        m[int(a):int(b)] = True
    return m


def job(args):
    sid, ref = args
    mdl = pickle.load(open(model_path(), "rb"))
    x, sr = sf.read(CORPUS / f"{sid}.wav", dtype="float64")
    m0 = stop_mask(x, sr, mdl)
    rs = {r: resyncs(CORPUS / f"{sid}.wav", CORPUS / f"{sid}.plan", r) for r in (50, 85)}
    out = {}
    for dname in ("clean",) + tuple(DEGR):
        y = x if dname == "clean" else sosfilt(DEGR[dname], x)
        a, model = bf.analysis(y, sr, ref)
        out[(dname, "model")] = model
        for arm, sig in (("none", y), ("fit", a)):
            for rate in (50, 85):
                ok = sum(abs(find_lag(sig, rp, b) - lag) <= 0 for rp, b, lag in rs[rate])
                out[(dname, arm, rate)] = (ok, len(rs[rate]))
            m = stop_mask(sig, sr, mdl)
            k = min(len(m), len(m0))
            inter, union = (m[:k] & m0[:k]).sum(), (m[:k] | m0[:k]).sum()
            out[(dname, arm, "det")] = (inter / max(union, 1), m.sum() / max(m0.sum(), 1))
    return sid, out


def main():
    ref = ref_bands()
    meta = json.loads((CORPUS / "meta.json").read_text(encoding="utf-8"))
    held = [s for s in sorted(meta) if meta[s]["split"] == "heldout"][:40]
    with ProcessPoolExecutor(max_workers=22) as ex:
        res = list(ex.map(job, [(s, ref) for s in held]))
    print(f"{'input':9} {'fitted (order,fc) most common':32} "
          f"{'lag50 none/fit':>16} {'lag85 none/fit':>16} {'det Jaccard none/fit':>22} {'stop-time ratio none/fit':>26}")
    for dname in ("clean",) + tuple(DEGR):
        models = [str(r[(dname, "model")]) for _, r in res]
        common = max(set(models), key=models.count)
        cols = []
        for rate in (50, 85):
            v = [tuple(sum(r[(dname, arm, rate)][i] for _, r in res) for i in (0, 1))
                 for arm in ("none", "fit")]
            cols.append(f"{v[0][0] / v[0][1]:.3f}/{v[1][0] / v[1][1]:.3f}")
        dj = [np.mean([r[(dname, arm, 'det')][0] for _, r in res]) for arm in ("none", "fit")]
        dr = [np.mean([r[(dname, arm, 'det')][1] for _, r in res]) for arm in ("none", "fit")]
        print(f"{dname:9} {common + f' ({models.count(common)}/{len(models)})':32} {cols[0]:>16} "
              f"{cols[1]:>16} {dj[0]:>10.3f}/{dj[1]:.3f} {dr[0]:>14.3f}/{dr[1]:.3f}")
    print("\nreal voices, whole sentence / first 1.5 s:")
    for v in ("realspeak", "scansoft"):
        fits = []
        for p in sorted((VOICES / v).glob("*.wav")):
            x, sr = sf.read(p, dtype="float64")
            x = resample_poly(x, 160, 441)
            fits.append((bf.fit(x, 8000, ref), bf.fit(x[:12000], 8000, ref)))
        print(f"  {v:10} " + "  ".join(f"{a}|{b}" for a, b in fits))
    tester = TESTER
    for n in ("original", "highpassed"):
        x, sr = sf.read(tester / f"Tornado emergency for Union City Michigan ({n}).wav", dtype="float64")
        print(f"  tester {n:10} whole {bf.fit(x, sr, ref)}  first 1.5 s {bf.fit(x[:12000], sr, ref)}")


if __name__ == "__main__":
    sys.exit(main())
