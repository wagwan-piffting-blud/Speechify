"""Does the lag search survive missing bass?

Target: what the walk does on full-band Tom, then the same bass cut applied
afterwards, t = HP(stretch(x)). Arms stretch y = HP(x) with the lag search on
  none    y itself (current plugin)
  oracle  x (the bass that was there; ceiling)
  match   y through an analysis-only EQ fitted so y's long-term spectrum
          matches Speechify Tom's (only the magnitude matters: the NCC is a
          self-similarity, so a filter's phase largely cancels)
Plans are the corpus ground truth, so the detector plays no part.
Score per file: share of 10 ms output frames with NCC(z, t) >= 0.98, and SNR.
"""
import json
import subprocess
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import butter, firwin2, lfilter, sosfilt, welch

from rfx_paths import EXE, WORK  # noqa: E402

CORPUS = WORK / "corpus"
REF_PSD = WORK / "tom_ltas_8k.npy"
NPERSEG = 512
DEGR = {
    "hp150x2": butter(2, 150.0, "high", fs=8000, output="sos"),
    "hp200x4": butter(4, 200.0, "high", fs=8000, output="sos"),
    "hp300x2": butter(2, 300.0, "high", fs=8000, output="sos"),
}


def speech_psd(x, sr):
    """Welch PSD over frames within 40 dB of the loudest."""
    w = NPERSEG
    nfr = len(x) // w
    if nfr < 2:
        return None
    fr = x[: nfr * w].reshape(nfr, w)
    e = 10 * np.log10((fr ** 2).mean(axis=1) + 1e-12)
    keep = fr[e > e.max() - 40]
    f, p = welch(keep.reshape(-1), fs=sr, nperseg=w)
    return p


def ref_psd():
    if REF_PSD.exists():
        return np.load(REF_PSD)
    meta = json.loads((CORPUS / "meta.json").read_text(encoding="utf-8"))
    acc, n = 0.0, 0
    for sid in sorted(meta):
        if meta[sid]["split"] != "tune":
            continue
        x, sr = sf.read(CORPUS / f"{sid}.wav", dtype="float64")
        p = speech_psd(x, sr)
        if p is not None:
            acc, n = acc + p, n + 1
    p = acc / n
    np.save(REF_PSD, p)
    return p


def match_fir(y, sr, ref, taps=511, max_boost_db=30.0):
    f = np.fft.rfftfreq(NPERSEG, 1.0 / sr)
    py = speech_psd(y, sr)
    g = np.sqrt(ref / np.maximum(py, 1e-20))
    band = (f >= 1000) & (f <= 3000)
    g = g / np.median(g[band])
    g = np.clip(g, 10 ** (-12 / 20), 10 ** (max_boost_db / 20))
    g[f < 40] = 0.0
    g[f > 1000] = 1.0
    h = firwin2(taps, f / (sr / 2), g)
    d = (taps - 1) // 2
    z = lfilter(h, 1.0, np.concatenate([y, np.zeros(d)]))[d:]
    return z


def walk(src, plan, rate, out, analysis=None):
    args = [EXE, str(src), str(out), str(rate), "--labels", str(plan), "--whole-phones"]
    if analysis is not None:
        args += ["--analysis", str(analysis)]
    subprocess.run(args, check=True, capture_output=True)
    z, _ = sf.read(out, dtype="float64")
    return z


def score(z, t, sr):
    m = min(len(z), len(t))
    w = sr // 100
    k = m // w
    a = z[: k * w].reshape(k, w)
    b = t[: k * w].reshape(k, w)
    e = np.sqrt((a * a).sum(1) * (b * b).sum(1))
    loud = (b * b).sum(1) > 1e-6 * w
    ncc = np.where(e > 0, (a * b).sum(1) / np.maximum(e, 1e-30), 1.0)
    same = float((ncc[loud] >= 0.98).mean()) if loud.any() else 1.0
    snr = 10 * np.log10((t[:m] ** 2).sum() / max(((z[:m] - t[:m]) ** 2).sum(), 1e-30))
    return same, snr


def job(args):
    sid, rate, ref = args
    x, sr = sf.read(CORPUS / f"{sid}.wav", dtype="float64")
    plan = CORPUS / f"{sid}.plan"
    rows = {}
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        tx = walk(CORPUS / f"{sid}.wav", plan, rate, td / "tx.wav")
        for dname, sos in DEGR.items():
            y = sosfilt(sos, x)
            t = sosfilt(sos, tx)
            sf.write(td / "y.wav", y, sr, subtype="FLOAT")
            sf.write(td / "a_match.wav", match_fir(y, sr, ref), sr, subtype="FLOAT")
            for arm, an in (("none", None), ("oracle", CORPUS / f"{sid}.wav"),
                            ("match", td / "a_match.wav")):
                z = walk(td / "y.wav", plan, rate, td / f"z_{arm}.wav", an)
                rows[(dname, arm)] = score(z, t, sr)
    return sid, rate, rows


def main():
    ref = ref_psd()
    meta = json.loads((CORPUS / "meta.json").read_text(encoding="utf-8"))
    held = [s for s in sorted(meta) if meta[s]["split"] == "heldout"][:40]
    jobs = [(s, r, ref) for s in held for r in (50, 85)]
    with ProcessPoolExecutor(max_workers=22) as ex:
        res = list(ex.map(job, jobs))
    for rate in (50, 85):
        print(f"\nrate {rate}: share of 10 ms frames matching HP(stretch(x)) (NCC>=0.98) / mean SNR dB")
        for dname in DEGR:
            line = f"  {dname:8}"
            for arm in ("none", "oracle", "match"):
                v = [r[(dname, arm)] for _, rt, r in res if rt == rate]
                line += f"  {arm:6} {np.mean([a for a, _ in v]):.3f} / {np.mean([b for _, b in v]):6.2f}"
            print(line)


if __name__ == "__main__":
    sys.exit(main())
