"""Decision-level version of lag_bass.py, free of path dependence.

Every resync of the full-band walk (state rp, search base) is replayed with the
search run on an analysis signal derived from the bass-cut input; a decision
agrees when it picks the same lag. Arms:
  none     the cut input (current plugin)
  match    LTAS-matching analysis EQ (lag_bass.match_fir)
  inverse  exact inverse of the cut, clamped at +40 dB (ceiling for any EQ)
"""
import json
import os
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import butter, sosfilt, sosfreqz, firwin2, lfilter

sys.path.insert(0, str(Path(__file__).parent))
from lag_bass import CORPUS, DEGR, EXE, NPERSEG, match_fir, ref_psd  # noqa: E402
from lag_bass import speech_psd as speech_psd_  # noqa: E402

DEGR_FC = {(2, DEGR["hp150x2"].tobytes()): 150.0, (4, DEGR["hp200x4"].tobytes()): 200.0,
           (2, DEGR["hp300x2"].tobytes()): 300.0}
ARMS = ("none", "match", "inverse", "inv_mp", "match_mp")

W, HOP, CORR, STRIDE = 80, 40, 160, 2
FLOOR = 250.0 / (32768.0 * 32768.0) * (80 / 80.0)


def resyncs(src, plan, rate):
    env = dict(os.environ, SPFY_RFX_TRACE="1")
    r = subprocess.run([EXE, str(src), os.devnull, str(rate), "--labels", str(plan),
                        "--whole-phones"], env=env, capture_output=True, text=True)
    out, last = [], None
    for ln in r.stderr.splitlines():
        if ln.startswith("frame out="):
            kv = dict(p.split("=") for p in ln.split()[1:5])
            last = (int(kv["rp"]), int(kv["ideal"]))
        elif ln.startswith("  -> np=") and last:
            np_ = int(ln.split("=")[1].split()[0])
            base = max(0, last[1] - W - HOP)
            out.append((last[0], base, np_ - base))
    return out


def at(m, i):
    return m[i] if 0 <= i < len(m) else 0.0


def find_lag(m, hist0, head0):
    """spfy_ratefx.c find_lag, including the one-in/one-out energy update."""
    grid = np.arange(0, CORR, STRIDE)
    pad = np.concatenate([m, np.zeros(CORR + W + 4)])
    hist = pad[hist0 + grid]
    h = pad[head0 + grid]
    energy = float(np.dot(h, h))
    best = float(np.dot(hist, h)) / np.sqrt(max(energy, FLOOR))
    best_lag, cur = 0, 0
    for k in range(STRIDE, W + 1, STRIDE):
        leave, enter = pad[head0 + cur], pad[head0 + cur + CORR]
        energy = enter * enter + (energy - leave * leave)
        cur += STRIDE
        c = float(np.dot(pad[head0 + cur + grid], hist))
        s = c / np.sqrt(max(energy, FLOOR))
        if s > best:
            best, best_lag = s, k
    return best_lag


def inverse(y, sos, sr, taps=1023, max_db=40.0):
    f = np.fft.rfftfreq(2048, 1.0 / sr)
    _, hresp = sosfreqz(sos, worN=f, fs=sr)
    g = np.minimum(1.0 / np.maximum(np.abs(hresp), 1e-9), 10 ** (max_db / 20))
    g[f < 30] = 0.0
    h = firwin2(taps, f / (sr / 2), g)
    d = (taps - 1) // 2
    return lfilter(h, 1.0, np.concatenate([y, np.zeros(d)]))[d:]


def inverse_mp(y, sos, sr):
    """Phase-exact inverse of a Butterworth HP: H_20/H_fc. Numerators of both are
    the same DC zeros, so the ratio is a stable all-pole/all-zero swap."""
    order = 2 * sos.shape[0]
    fc = DEGR_FC[order, sos.tobytes()]
    s20 = butter(order, 20.0, "high", fs=sr, output="sos")
    z = y
    for k in range(sos.shape[0]):
        b20, a20 = s20[k, :3], s20[k, 3:]
        bfc, afc = sos[k, :3], sos[k, 3:]
        z = lfilter(afc * (b20[0] / bfc[0]), a20, z)
    return z


def min_phase_fir(gain, n_fft=4096):
    """Cepstral minimum-phase FIR from a magnitude response on rfft bins of n_fft."""
    logm = np.log(np.maximum(gain, 1e-6))
    c = np.fft.irfft(logm, n_fft)
    fold = np.zeros(n_fft)
    fold[0] = c[0]
    fold[1:n_fft // 2] = 2 * c[1:n_fft // 2]
    fold[n_fft // 2] = c[n_fft // 2]
    h = np.fft.irfft(np.exp(np.fft.rfft(fold)), n_fft)
    return h[: n_fft // 4]


def match_mp(y, sr, ref, max_boost_db=30.0):
    f = np.fft.rfftfreq(NPERSEG, 1.0 / sr)
    py = speech_psd_(y, sr)
    g = np.sqrt(ref / np.maximum(py, 1e-20))
    band = (f >= 1000) & (f <= 3000)
    g = g / np.median(g[band])
    g = np.clip(g, 10 ** (-12 / 20), 10 ** (max_boost_db / 20))
    g[f > 1000] = 1.0
    ff = np.fft.rfftfreq(4096, 1.0 / sr)
    gg = np.interp(ff, f, g)
    gg[ff < 30] = gg[ff < 30] * (ff[ff < 30] / 30.0) ** 2
    return lfilter(min_phase_fir(gg), 1.0, y)


def job(args):
    sid, rate, ref = args
    x, sr = sf.read(CORPUS / f"{sid}.wav", dtype="float64")
    rs = resyncs(CORPUS / f"{sid}.wav", CORPUS / f"{sid}.plan", rate)
    out = {}
    self_ok = sum(find_lag(x, rp, b) == lag for rp, b, lag in rs)
    out["selfcheck"] = (self_ok, len(rs))
    for dname, sos in DEGR.items():
        y = sosfilt(sos, x)
        arms = {"none": y, "match": match_fir(y, sr, ref), "inverse": inverse(y, sos, sr),
                "inv_mp": inverse_mp(y, sos, sr), "match_mp": match_mp(y, sr, ref)}
        for arm, a in arms.items():
            agree = near = 0
            for rp, b, lag in rs:
                l2 = find_lag(a, rp, b)
                agree += l2 == lag
                near += abs(l2 - lag) <= STRIDE
            out[(dname, arm)] = (agree, near, len(rs))
    return sid, rate, out


def main():
    ref = ref_psd()
    meta = json.loads((CORPUS / "meta.json").read_text(encoding="utf-8"))
    held = [s for s in sorted(meta) if meta[s]["split"] == "heldout"][:40]
    jobs = [(s, r, ref) for s in held for r in (50, 85)]
    with ProcessPoolExecutor(max_workers=22) as ex:
        res = list(ex.map(job, jobs))
    sc = [r["selfcheck"] for _, _, r in res]
    print(f"replay self-check (x vs trace): {sum(a for a, _ in sc)}/{sum(b for _, b in sc)}")
    for rate in (50, 85):
        print(f"\nrate {rate}: resync decisions identical to full-band (within +-{STRIDE} samples)")
        for dname in DEGR:
            line = f"  {dname:8}"
            for arm in ARMS:
                v = [r[(dname, arm)] for _, rt, r in res if rt == rate]
                n = sum(c for _, _, c in v)
                line += (f"  {arm:7} {sum(a for a, _, _ in v) / n:.3f} "
                         f"({sum(b for _, b, _ in v) / n:.3f})")
            print(line)


if __name__ == "__main__":
    sys.exit(main())
