"""verify_nyq over every job in a matrix, all channels, one row per job."""
import json
import pickle
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).parent))
import bass_fit as bf  # noqa: E402
import rfx_features as rf  # noqa: E402
import train_detector as td  # noqa: E402
from verify_nyq import EXE, segs_from_plan  # noqa: E402

MDL = pickle.load(open(td.model_path(), "rb"))


def source_fc(j):
    """spfy_rate_core.lsp rfx-source-fc."""
    s = j.get("source", 0)
    fc = {1: 130.0, 2: 70.0}.get(s)
    if s == 3 and j.get("cutoff", 150) > 0:
        fc = float(j.get("cutoff", 150))
    return fc


def check(j):
    nyq, src, plan = Path(j["out"]), j["in"], j["plan"]
    ref = nyq.with_name(nyq.stem + "_cref.wav")
    fc = source_fc(j)
    extra = ["--source-hp", str(fc)] if fc else []
    r = subprocess.run([EXE, src, str(ref), str(j["rate"]), "--labels", plan,
                        "--whole-phones"] + extra, capture_output=True, text=True)
    if r.returncode != 0:
        return j, None, r.stderr
    a, sr = sf.read(nyq, dtype="float64", always_2d=True)
    b, _ = sf.read(ref, dtype="float64", always_2d=True)
    # Audacity's 16-bit export clips; the C reference is float.
    b = np.clip(b, -1.0, 32767.0 / 32768.0)
    m = min(len(a), len(b))
    d = np.abs(a[:m] - b[:m]) * 32768.0
    corr = min(float(np.corrcoef(a[:m, c], b[:m, c])[0, 1]) for c in range(a.shape[1]))
    x, sr0 = sf.read(src, dtype="float64", always_2d=True)
    xm = x.mean(axis=1)
    F, _ = rf.feature_matrix(bf.unbass(xm, fc, sr0) if fc else xm, sr0)
    s, e = td.postprocess(MDL["clf"].predict_proba(F)[:, 1], *MDL["pp"])
    hop, win = rf.geometry(sr0)
    py = [(int(p) * hop + win // 2, min(len(x), int(q) * hop + win // 2)) for p, q in zip(s, e)]
    ny = segs_from_plan(plan)
    nmatch = sum(1 for k in py if k in set(ny))
    return j, {"len": (len(a), len(b)), "maxd": float(d.max()), "n16": int((d > 16).sum()),
               "corr": corr, "det": (len(py), len(ny), nmatch), "ratio": len(a) / len(x)}, None


def main():
    jobs = json.loads(Path(sys.argv[1]).read_text())
    with ThreadPoolExecutor(max_workers=16) as ex:
        rows = list(ex.map(check, jobs))
    bad = 0
    print(f"{'file':34} {'rate':>4} {'nyq_n':>8} {'C_n':>8} {'x':>6} {'maxLSB':>7} {'>16':>5} "
          f"{'corr':>9} {'det py/ny/same':>15}")
    for j, s, err in rows:
        name = Path(j["out"]).name
        if err:
            print(f"{name:34} ERROR {err.strip()[:80]}")
            bad += 1
            continue
        ok = abs(s["len"][0] - s["len"][1]) <= 1 and s["n16"] == 0 and \
            s["det"][0] == s["det"][1] == s["det"][2]
        bad += 0 if ok else 1
        print(f"{name:34} {j['rate']:>4} {s['len'][0]:>8} {s['len'][1]:>8} {s['ratio']:>6.3f} "
              f"{s['maxd']:>7.1f} {s['n16']:>5} {s['corr']:>9.6f} "
              f"{'%d/%d/%d' % s['det']:>15}{'' if ok else '  <-- MISMATCH'}")
    print(f"\n{len(rows) - bad}/{len(rows)} jobs match the C reference and the Python detector")


if __name__ == "__main__":
    main()
