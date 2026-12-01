"""Parametric bass-deficit fit and its phase-exact inverse (analysis signal only).

The selection's speech-frame LTAS is compared with Speechify Tom's in third-octave
bands 45-1000 Hz, normalised at 500-2000 Hz. The deficit is modelled as a
Butterworth highpass, attenuation 10*log10(1 + (fc/f)^(2n)); n in 1..4 and fc on
a 5 Hz grid are fitted by least squares. The analysis signal is the input through
H_20/H_fc (same DC zeros, so a stable pole swap): exact in phase above ~40 Hz.
"""
import numpy as np
from scipy.signal import butter, lfilter, welch

FC_GRID = np.arange(30.0, 405.0, 5.0)
FLOOR_FC = 45.0
BANDS = [(lo, lo * 2 ** (1 / 3)) for lo in 45.0 * 2 ** (np.arange(0, 14) / 3)]
BANDS = [(lo, hi) for lo, hi in BANDS if hi <= 1000.0]
NORM = (500.0, 2000.0)
NPERSEG = 1024


def speech_ltas(x, sr):
    w = NPERSEG
    nfr = len(x) // w
    if nfr < 1:
        return None, None
    fr = x[: nfr * w].reshape(nfr, w)
    e = 10 * np.log10((fr ** 2).mean(1) + 1e-12)
    keep = fr[e > e.max() - 30]
    f, p = welch(keep.reshape(-1), fs=sr, nperseg=w)
    return f, p


def band_db(f, p):
    nb = 10 * np.log10(p[(f >= NORM[0]) & (f < NORM[1])].mean() + 1e-30)
    return np.array([10 * np.log10(p[(f >= lo) & (f < hi)].mean() + 1e-30) - nb
                     for lo, hi in BANDS])


def fit(x, sr, ref_bands):
    """-> (order, fc) or None when no deficit is found."""
    f, p = speech_ltas(x, sr)
    if f is None:
        return None
    deficit = ref_bands - band_db(f, p)
    fcen = np.array([np.sqrt(lo * hi) for lo, hi in BANDS])
    best = (np.sum(deficit ** 2), None)
    for n in (1, 2, 3, 4):
        for fc in FC_GRID:
            model = 10 * np.log10(1 + (fc / fcen) ** (2 * n))
            off = np.mean(deficit - model)
            err = np.sum((deficit - model - off) ** 2)
            if err < best[0]:
                best = (err, (n, float(fc)))
    if best[1] is None or best[1][1] < FLOOR_FC:
        return None
    return best[1]


def inverse(y, sr, order, fc):
    s_lo = butter(order, 20.0, "high", fs=sr, output="sos")
    s_fc = butter(order, fc, "high", fs=sr, output="sos")
    z = y
    for k in range(s_fc.shape[0]):
        b_lo, a_lo = s_lo[k, :3], s_lo[k, 3:]
        b_fc, a_fc = s_fc[k, :3], s_fc[k, 3:]
        z = lfilter(a_fc * (b_lo[0] / b_fc[0]), a_lo, z)
    return z


def _hp_den(fc, sr):
    w = 2.0 * np.pi * fc / sr
    cw, alpha = np.cos(w), np.sin(w) / np.sqrt(2.0)
    return np.array([1.0 + alpha, -2.0 * cw, 1.0 - alpha]), cw


UNBASS_LO = 20.0


def unbass(x, fc, sr, lo=None):
    """spfy_rate_core.lsp rfx-unbass: g * A_fc(z) / A_lo(z)."""
    af, cwf = _hp_den(fc, sr)
    al, cwl = _hp_den(UNBASS_LO if lo is None else lo, sr)
    g = (1.0 + cwl) / (1.0 + cwf)
    return lfilter(g * af / al[0], al / al[0], x)


def analysis(x, sr, ref_bands):
    m = fit(x, sr, ref_bands)
    return (x if m is None else inverse(x, sr, *m)), m
