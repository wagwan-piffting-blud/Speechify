"""The shipped form of the fix: fixed source presets through rfx-unbass (RBJ form).

Synthetic: held-out Speechify Tom through the tester's cut (2nd-order 150 Hz),
undone with the 'Other' preset at 150; plus clean input with each preset, to
show what a wrong preset costs. Same lag-replay and detector scores as fit_eval.
"""
import json
import pickle
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import sosfilt

sys.path.insert(0, str(Path(__file__).parent))
import bass_fit as bf  # noqa: E402
import train_detector as td  # noqa: E402
from fit_eval import stop_mask  # noqa: E402
from lag_bass import CORPUS, DEGR  # noqa: E402
from lag_decisions import find_lag, resyncs  # noqa: E402

CASES = [("clean", None, None), ("clean", "realspeak", 130.0), ("clean", "scansoft", 70.0),
         ("hp150x2", None, None), ("hp150x2", "other150", 150.0), ("hp150x2", "realspeak", 130.0),
         ("hp200x4", None, None), ("hp200x4", "other200", 200.0)]


def job(sid):
    mdl = pickle.load(open(td.model_path(), "rb"))
    x, sr = sf.read(CORPUS / f"{sid}.wav", dtype="float64")
    m0 = stop_mask(x, sr, mdl)
    rs = {r: resyncs(CORPUS / f"{sid}.wav", CORPUS / f"{sid}.plan", r) for r in (50, 85)}
    out = {}
    for dname, pname, fc in CASES:
        y = x if dname == "clean" else sosfilt(DEGR[dname], x)
        a = y if fc is None else bf.unbass(y, fc, sr).astype(np.float32).astype(np.float64)
        row = []
        for rate in (50, 85):
            row.append((sum(find_lag(a, rp, b) == lag for rp, b, lag in rs[rate]), len(rs[rate])))
        m = stop_mask(a, sr, mdl)
        k = min(len(m), len(m0))
        row.append(((m[:k] & m0[:k]).sum() / max((m[:k] | m0[:k]).sum(), 1),
                    m.sum() / max(m0.sum(), 1)))
        out[(dname, pname)] = row
    return out


def job_lo(args):
    sid, lo = args
    bf.UNBASS_LO = lo
    return job(sid)


def main():
    meta = json.loads((CORPUS / "meta.json").read_text(encoding="utf-8"))
    held = [s for s in sorted(meta) if meta[s]["split"] == "heldout"][:60]
    los = [float(v) for v in sys.argv[1:]] or [bf.UNBASS_LO]
    with ProcessPoolExecutor(max_workers=22) as ex:
        allres = list(ex.map(job_lo, [(s, lo) for lo in los for s in held]))
    for i, lo in enumerate(los):
        print(f"\n--- inverse floor {lo:.0f} Hz")
        report(allres[i * len(held):(i + 1) * len(held)])


def report(res):
    print(f"{'input':8} {'preset':10} {'lag50':>6} {'lag85':>6} {'detJacc':>8} {'stop-time':>10}")
    for dname, pname, _ in CASES:
        rows = [r[(dname, pname)] for r in res]
        l50 = sum(r[0][0] for r in rows) / sum(r[0][1] for r in rows)
        l85 = sum(r[1][0] for r in rows) / sum(r[1][1] for r in rows)
        dj = np.mean([r[2][0] for r in rows])
        dr = np.mean([r[2][1] for r in rows])
        print(f"{dname:8} {str(pname):10} {l50:6.3f} {l85:6.3f} {dj:8.3f} {dr:10.3f}")


if __name__ == "__main__":
    sys.exit(main())
