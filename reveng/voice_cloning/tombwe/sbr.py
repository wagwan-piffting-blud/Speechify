"""SBR-style high band: harmonic fine structure from the model's own 1-3 kHz band (SRC; the model matches Nuance's
harmonicity there, not above 4 kHz), single-sideband shifted up by 3 and 5 kHz (SHIFTS), re-shaped to the model's smoothed 4-8 kHz envelope (9 bins x 3 frames of a 512/128 STFT).
  python sbr.py CHECKPOINT    measure on held-out Nuance via the channel and on tom8 (voiced flatness 4.2-7 kHz,
                              and 4-8 kHz envelope LSD vs the clean target)"""
import json
import sys
from pathlib import Path

import numpy as np
import torch
from scipy import signal as sg

SR, NFFT, HOP = 16000, 512, 128
SRC = (1000, 3000)
SHIFTS = (3000, 5000)
_BP = sg.firwin(255, list(SRC), fs=SR, pass_zero=False)
_HP = sg.firwin(255, 4000, fs=SR, pass_zero=False)


def _shift(x, df):
    a = sg.hilbert(x)
    t = np.arange(len(x)) / SR
    return np.real(a * np.exp(2j * np.pi * df * t))


def _smooth(m):
    k = np.ones((9, 3)) / 27
    return np.sqrt(np.maximum(sg.convolve2d(m ** 2, k, mode="same", boundary="symm"), 1e-20))


def sbr_hb(y):
    """y = model output at 16 kHz. Returns the replacement 4-8 kHz band."""
    src = sg.oaconvolve(y, _BP, mode="same")
    seed = sum(_shift(src, df) for df in SHIFTS)
    f, _, Y = sg.stft(y, SR, nperseg=NFFT, noverlap=NFFT - HOP)
    _, _, S = sg.stft(seed, SR, nperseg=NFFT, noverlap=NFFT - HOP)
    hb = f >= 4000
    G = np.zeros_like(S)
    G[hb] = S[hb] * (_smooth(np.abs(Y[hb])) / _smooth(np.abs(S[hb])))
    _, out = sg.istft(G, SR, nperseg=NFFT, noverlap=NFFT - HOP)
    return sg.oaconvolve(out[:len(y)], _HP, mode="same")


GATE_LO, GATE_HI, GATE_DB, FRIC_MARGIN = -70.0, -60.0, 20.0, 6.0


def _frame_db(x, hop=80, win=320):
    n = len(x) // hop + 1
    p = np.pad(x, (win // 2, win))
    return np.array([10 * np.log10(np.mean(p[i * hop:i * hop + win] ** 2) + 1e-20) for i in range(n)])


def hb_gate(hb, lb):
    """Downward expander on the added band (dBFS, 20 ms window, 5 ms hop): -GATE_DB at or below GATE_LO, untouched at
    or above GATE_HI. Frames whose added band is within FRIC_MARGIN dB of the low band (fricatives) are never gated;
    pause hiss sits ~18 dB under the room tone. Levels are max-filtered over +-10 ms so onsets open early.
    Measured 2026-10-29: pause frames p50 -77 / p95 -69 dBFS; AudioSR's pauses -86."""
    from scipy.ndimage import maximum_filter1d, uniform_filter1d
    hop = 80
    lvl = maximum_filter1d(_frame_db(hb), 5)
    llb = maximum_filter1d(_frame_db(lb), 5)
    n = len(lvl)
    g_db = -GATE_DB * np.clip((GATE_HI - lvl) / (GATE_HI - GATE_LO), 0, 1)
    g_db[lvl > llb - FRIC_MARGIN] = 0.0
    g_db = uniform_filter1d(g_db, 5)
    g = 10 ** (np.interp(np.arange(len(hb)), np.arange(n) * hop, g_db) / 20)
    return hb * g


def with_sbr(y, low=None, gate=True):
    """Replace y's band above 4 kHz with sbr_hb(y) (expanded by hb_gate); keep `low` (or y) below it."""
    lp = -_HP.copy()
    lp[127] += 1
    base = sg.oaconvolve(low if low is not None else y, lp, mode="same")
    hb = sbr_hb(y)
    return base + (hb_gate(hb, base) if gate else hb)


def env_lsd(a, b):
    f, _, A = sg.stft(a, SR, nperseg=NFFT, noverlap=NFFT - HOP)
    _, _, B = sg.stft(b, SR, nperseg=NFFT, noverlap=NFFT - HOP)
    hb = f >= 4000
    ea, eb = _smooth(np.abs(A[hb])), _smooth(np.abs(B[hb]))
    e = (np.abs(B) ** 2).sum(0)
    m = e > np.percentile(e, 40)
    return float(np.sqrt(((20 * np.log10(ea[:, m] / eb[:, m])) ** 2).mean()))


def main():
    from degrade import degrade
    from demo_page import ASR, RECS, TOM8, riff
    from indomain_page import WORK, APNet_BWE_Model, AttrDict, flatness, run
    ck = Path(sys.argv[1])
    h = AttrDict(json.loads((ck.parent / "config.json").read_text()))
    dev = "cuda"
    model = APNet_BWE_Model(h).to(dev)
    model.load_state_dict(torch.load(ck, map_location=dev, weights_only=False)["generator"])
    model.eval()
    d = WORK / "tombwe" / "data"
    hr = np.memmap(d / "hr16.f32", np.float32, "r")
    sp = json.load(open(d / "spans.json"))
    fir = np.load(d / "eq_fir.npy")
    gain = json.load(open(d / "level.json"))["gain"]
    r = {"target": [], "model": [], "model+SBR": []}
    lsd = {"model": [], "model+SBR": []}
    for bi in (3, 30, 60, 90, 120, 140):
        a, _ = sp["val"][bi]
        x = np.asarray(hr[a:a + SR * 6], np.float64) * gain
        y = run(model, h, degrade(x, fir, 1.0, SR), dev)
        z = with_sbr(y)
        for k, v in (("target", x), ("model", y), ("model+SBR", z)):
            r[k].append(flatness(v, lo=4200, hi=7000))
        lsd["model"].append(env_lsd(y, x))
        lsd["model+SBR"].append(env_lsd(z, x))
    print("held-out Nuance, voiced flatness 4.2-7 kHz:", "  ".join(f"{k} {np.median(v):.3f}" for k, v in r.items()))
    print("held-out Nuance, 4-8 kHz envelope LSD vs target (dB):",
          "  ".join(f"{k} {np.median(v):.2f}" for k, v in lsd.items()))
    ents, xa = riff(ASR)
    t8 = np.load(TOM8, mmap_mode="r")
    starts = {nm: o for o, nm in ents}
    ends = dict(zip([nm for _, nm in ents], [o for o, _ in ents[1:]] + [len(xa)]))
    ft = []
    for want in RECS:
        nm = next(n for n in starts if want.lower() in n.lower())
        s, e = starts[nm], ends[nm]
        up = sg.resample_poly(np.asarray(t8[s // 2:e // 2], np.float64) / 32768, 2, 1)[:e - s]
        ft.append(flatness(with_sbr(run(model, h, up, dev)), lo=4200, hi=7000))
    print(f"tom8 -> model+SBR voiced flatness 4.2-7 kHz: {np.median(ft):.3f}  (AudioSR 0.184, Nuance 0.271)")


if __name__ == "__main__":
    main()
