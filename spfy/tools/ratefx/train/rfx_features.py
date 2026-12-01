"""Plosive-detector features, written to be reproduced in Nyquist exactly.

Every operation here has a one-to-one Nyquist counterpart:
    lowpass2 / highpass2      RBJ biquads, dspprims.lsp nyq:lowpass2/highpass2
    mult s s + snd-avg        window average, OP-AVERAGE, step = 1 ms
    the rest                  per-frame arithmetic done in XLISP

Frames: hop = round(sr/1000), window = round(5 * sr/1000), frame k covers
samples [k*hop, k*hop + win). snd-avg emits a frame only while a full window
fits, so the frame count is floor((n - win)/hop) + 1.
"""
import math

import numpy as np
from scipy.signal import lfilter

LOCAL_MS = 300
OFFSETS = (-100, -60, -40, -25, -15, -8, -4, 0, 4, 8, 15, 25, 40, 60, 100)
FLOOR_DB = -100.0
BANDS = ("all", "lf", "mid", "hf")


def _biquad(x, b0, b1, b2, a0, a1, a2):
    a0r = 1.0 / a0
    return lfilter([b0 * a0r, b1 * a0r, b2 * a0r], [1.0, a1 * a0r, a2 * a0r], x)


def lowpass2(x, hz, sr, q=0.7071):
    w = 2.0 * math.pi * hz / sr
    cw, sw = math.cos(w), math.sin(w)
    alpha = sw * math.sinh(0.5 / q)
    b1 = 1.0 - cw
    return _biquad(x, 0.5 * b1, b1, 0.5 * b1, 1.0 + alpha, -2.0 * cw, 1.0 - alpha)


def highpass2(x, hz, sr, q=0.7071):
    w = 2.0 * math.pi * hz / sr
    cw, sw = math.cos(w), math.sin(w)
    alpha = sw * math.sinh(0.5 / q)
    b1 = -1.0 - cw
    return _biquad(x, -0.5 * b1, b1, -0.5 * b1, 1.0 + alpha, -2.0 * cw, 1.0 - alpha)


def geometry(sr):
    """Half-up rounding, as (truncate (+ x 0.5)) in the Nyquist port."""
    hop = max(1, int(math.floor(sr / 1000.0 + 0.5)))
    win = max(1, int(math.floor(5.0 * sr / 1000.0 + 0.5)))
    return hop, win


def frame_energy(y, sr):
    hop, win = geometry(sr)
    p = y.astype(np.float64) ** 2
    c = np.concatenate([[0.0], np.cumsum(p)])
    nfr = (len(y) - win) // hop + 1 if len(y) >= win else 0
    k = np.arange(nfr) * hop
    e = (c[k + win] - c[k]) / win
    return 10.0 * np.log10(np.maximum(e, 1e-10))


def bands(x, sr):
    top = min(3800.0, 0.45 * sr)
    full = lowpass2(x, top, sr)
    return {
        "all": frame_energy(full, sr),
        "lf": frame_energy(lowpass2(x, 400.0, sr), sr),
        "mid": frame_energy(lowpass2(highpass2(x, 400.0, sr), 2500.0, sr), sr),
        "hf": frame_energy(lowpass2(highpass2(x, 2500.0, sr), top, sr), sr),
    }


def local_max(e, half):
    """Max over [i-half, i+half] clipped to the file; edge replication gives
    the same maximum as clipping."""
    from scipy.ndimage import maximum_filter1d
    return maximum_filter1d(e, size=2 * half + 1, mode="nearest")


def feature_matrix(x, sr):
    """Returns (F, names). Row k is frame k; the frame's time is its centre."""
    b = bands(x, sr)
    n = len(b["all"])
    ref = local_max(b["all"], LOCAL_MS)
    rel = {k: np.maximum(v - ref, FLOOR_DB) for k, v in b.items()}
    cols, names = [], []
    idx = np.arange(n)
    for k in BANDS:
        for d in OFFSETS:
            j = np.clip(idx + d, 0, n - 1)
            cols.append(rel[k][j])
            names.append(f"{k}@{d}")
    for d in OFFSETS:
        j = np.clip(idx + d, 0, n - 1)
        cols.append(rel["hf"][j] - rel["all"][j])
        names.append(f"tilt@{d}")
    for d in (4, 8, 15):
        jp = np.clip(idx + d, 0, n - 1)
        jm = np.clip(idx - d, 0, n - 1)
        cols.append(rel["hf"][jp] - rel["hf"][jm])
        names.append(f"dhf{d}")
        cols.append(rel["all"][jp] - rel["all"][jm])
        names.append(f"dall{d}")
    return np.stack(cols, axis=1).astype(np.float32), names


def frame_centres(n_frames, sr):
    hop, win = geometry(sr)
    return np.arange(n_frames) * hop + win // 2
