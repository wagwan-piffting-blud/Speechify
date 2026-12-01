"""
Pass 2 — shared acoustic feature extraction (librosa-free, NO numba).

librosa/numba caused a hard import/JIT deadlock on this Windows env (0% CPU
stall), so this module depends only on numpy + scipy + soundfile + pyworld.
F0 via pyworld HARVEST+StoneMask, with octave + low-energy cleaning so phrase
tails (creak) are trustworthy. A small numpy log-mel is provided for the timbre
check. Contours are compared on a fixed normalized-time grid (linear time-
normalization); the diff driver calibrates misalignment away with a within-
engine leave-one-out floor, so no DTW is needed. Imported by diff_report.py.
"""
from math import gcd

import numpy as np
import soundfile as sf
import pyworld as pw
from scipy.signal import resample_poly, medfilt

FRAME_PERIOD_MS = 5.0
F0_FLOOR = 60.0
F0_CEIL = 320.0           # male Tom; tight ceil curbs octave errors
SEMITONE_REF_HZ = 100.0   # musical anchor for st conversion
GRID = 200                # normalized-time points for contour comparison
N_MEL = 20
MEL_FMAX = 4000.0         # cap to 8 kHz-Nyquist band shared by spfy + refs


def load_mono(path, target_sr):
    """Load audio as float64 mono at target_sr (scipy resample_poly)."""
    x, sr = sf.read(str(path), dtype="float64")
    if x.ndim > 1:
        x = x.mean(axis=1)
    if sr != target_sr:
        g = gcd(int(sr), int(target_sr))
        x = resample_poly(x, target_sr // g, sr // g)
        sr = target_sr
    return np.ascontiguousarray(x, dtype="float64"), sr


def energy_trim(x, sr, frame_ms=20, thresh_rel=0.04):
    """Trim leading/trailing silence so spfy output and refs compare
    speech-onset to speech-offset."""
    fl = int(sr * frame_ms / 1000)
    if fl <= 0 or len(x) < fl:
        return x
    n = len(x) // fl
    rms = np.sqrt((x[:n * fl].reshape(n, fl) ** 2).mean(axis=1))
    if rms.max() <= 0:
        return x
    act = np.where(rms > thresh_rel * rms.max())[0]
    if len(act) == 0:
        return x
    return x[act[0] * fl: min(len(x), (act[-1] + 1) * fl)]


def hz_to_st(f0, ref=SEMITONE_REF_HZ):
    st = np.full(f0.shape, np.nan)
    v = f0 > 0
    st[v] = 12.0 * np.log2(f0[v] / ref)
    return st


def short_time_rms(x, sr, frame_ms=20, hop_ms=FRAME_PERIOD_MS):
    fl = max(1, int(sr * frame_ms / 1000))
    hop = max(1, int(sr * hop_ms / 1000))
    n = 1 + max(0, (len(x) - fl) // hop)
    out = np.empty(n)
    for i in range(n):
        seg = x[i * hop: i * hop + fl]
        out[i] = np.sqrt((seg ** 2).mean()) if len(seg) else 0.0
    return out


def clean_f0_octave(f0, rms):
    """Fix octave (½× / 2×) errors by pulling voiced frames toward the phrase
    median, and drop very-low-energy voiced frames (creak/noise at tails that
    pyworld mis-tracks). Operates in Hz; 0 = unvoiced."""
    out = f0.astype(float).copy()
    v = out > 0
    if v.sum() < 3:
        return out
    med = np.median(out[v])
    for i in np.flatnonzero(v):
        while out[i] > 1.7 * med:
            out[i] /= 2.0
        while out[i] < 0.58 * med:
            out[i] *= 2.0
    if rms is not None and len(rms) == len(out):
        peak = rms.max() or 1.0
        out[(out > 0) & (rms < 0.04 * peak)] = 0.0
    return out


def smooth_st(st, k=5):
    """Median-filter the voiced F0-st sequence to kill isolated spikes."""
    out = st.copy()
    idx = np.flatnonzero(~np.isnan(st))
    if len(idx) >= k:
        out[idx] = medfilt(st[idx], k)
    return out


_MEL_FB = {}


def _mel_fb(sr, n_fft, n_mel, fmin=50.0, fmax=MEL_FMAX):
    key = (sr, n_fft, n_mel, fmin, fmax)
    if key in _MEL_FB:
        return _MEL_FB[key]
    hz2mel = lambda f: 2595.0 * np.log10(1.0 + f / 700.0)
    mel2hz = lambda m: 700.0 * (10.0 ** (m / 2595.0) - 1.0)
    pts = mel2hz(np.linspace(hz2mel(fmin), hz2mel(fmax), n_mel + 2))
    bins = np.floor((n_fft + 1) * pts / sr).astype(int)
    fb = np.zeros((n_mel, n_fft // 2 + 1))
    for m in range(1, n_mel + 1):
        l, c, r = bins[m - 1], bins[m], bins[m + 1]
        c = max(c, l + 1)
        r = max(r, c + 1)
        for k in range(l, c):
            fb[m - 1, k] = (k - l) / (c - l)
        for k in range(c, min(r, fb.shape[1])):
            fb[m - 1, k] = (r - k) / (r - c)
    _MEL_FB[key] = fb
    return fb


def log_mel(x, sr, n_fft=400, n_mel=N_MEL):
    hop = int(round(sr * FRAME_PERIOD_MS / 1000.0))
    win = np.hanning(n_fft)
    fb = _mel_fb(sr, n_fft, n_mel)
    n = 1 + max(0, (len(x) - n_fft) // hop)
    out = np.empty((n_mel, n))
    for i in range(n):
        seg = x[i * hop: i * hop + n_fft]
        if len(seg) < n_fft:
            seg = np.pad(seg, (0, n_fft - len(seg)))
        mag = np.abs(np.fft.rfft(seg * win)) ** 2
        out[:, i] = np.log(fb @ mag + 1e-8)
    return out


def mfcc(x, sr, n_mfcc=13, cms=True):
    """MFCC (DCT of log-mel), channel-robust. Drops c0 (overall level) and
    applies cepstral-mean subtraction — a fixed channel filter is additive in
    the cepstral domain, so CMS removes the NWR broadcast EQ, isolating
    *phonetic* content for v3-vs-v4 comparison."""
    from scipy.fft import dct
    lm = log_mel(x, sr)
    m = dct(lm, type=2, axis=0, norm="ortho")[1:n_mfcc + 1]
    if cms and m.shape[1] > 0:
        m = m - m.mean(axis=1, keepdims=True)
    return m


def extract(x, sr):
    """F0/RMS on a 5 ms grid + a time-averaged voiced log-mel (timbre)."""
    f0, t = pw.harvest(x, sr, f0_floor=F0_FLOOR, f0_ceil=F0_CEIL,
                       frame_period=FRAME_PERIOD_MS)
    f0 = pw.stonemask(x, f0, t, sr)
    rms = short_time_rms(x, sr)
    mel = log_mel(x, sr)
    L = min(len(f0), len(rms), mel.shape[1])
    f0 = clean_f0_octave(f0[:L], rms[:L])
    st = smooth_st(hz_to_st(f0))
    voiced = ~np.isnan(st)
    mean_mel = (np.nanmean(mel[:, :L][:, voiced], axis=1)
                if voiced.any() else np.full(N_MEL, np.nan))
    return {"f0_hz": f0, "f0_st": st, "rms": rms[:L], "mean_mel": mean_mel,
            "dur_ms": 1000.0 * len(x) / sr, "L": L}


def load_features(path, sr, trim=True):
    x, _ = load_mono(path, sr)
    if trim:
        x = energy_trim(x, sr)
    feat = extract(x, sr)
    feat["x"] = x
    return feat


def resample_grid(y, n=GRID):
    """Linear time-normalize a per-frame series to n points; unvoiced regions
    preserved (grid point whose nearest source frame was NaN stays NaN)."""
    y = np.asarray(y, float)
    L = len(y)
    if L == 0:
        return np.full(n, np.nan)
    xi = np.linspace(0, L - 1, n)
    finite = ~np.isnan(y)
    if finite.sum() < 2:
        return np.full(n, np.nan)
    out = np.interp(xi, np.flatnonzero(finite), y[finite])
    nn = np.clip(np.round(xi).astype(int), 0, L - 1)
    out[np.isnan(y[nn])] = np.nan
    return out


# --- contour-summary metrics (operate on any per-frame f0_st array) --------

def decl_slope_st(f0_st, lo=0.05, hi=0.85):
    """Declination slope (st/phrase) over the BODY [lo,hi] of normalized time —
    excludes the final fall. Negative = falling."""
    L = len(f0_st)
    if L < 8:
        return np.nan
    seg = f0_st[int(lo * L):int(hi * L)]
    v = ~np.isnan(seg)
    if v.sum() < 4:
        return np.nan
    tt = np.arange(len(seg)) / max(1, len(seg) - 1)
    a, _ = np.polyfit(tt[v], seg[v], 1)
    return float(a)


def terminal_fall_st(f0_st):
    """Phrase-final fall depth (st): median over [0.2,0.5] body minus median
    over the final 15% voiced. Positive = falls at the end."""
    L = len(f0_st)
    if L < 8:
        return np.nan
    body = f0_st[int(0.2 * L):int(0.5 * L)]
    body = body[~np.isnan(body)]
    tail = f0_st[int(0.85 * L):]
    tail = tail[~np.isnan(tail)]
    if len(body) < 2 or len(tail) < 1:
        return np.nan
    return float(np.median(body) - np.median(tail))


def voiced_median_st(f0_st):
    v = f0_st[~np.isnan(f0_st)]
    return float(np.median(v)) if len(v) else np.nan


def voiced_iqr_st(f0_st):
    v = f0_st[~np.isnan(f0_st)]
    return float(np.percentile(v, 75) - np.percentile(v, 25)) if len(v) else np.nan


def rmse_nan(a, b):
    m = ~np.isnan(a) & ~np.isnan(b)
    return float(np.sqrt(np.mean((a[m] - b[m]) ** 2))) if m.sum() >= 4 else np.nan


def mel_shape_dist(a, b):
    """Distance between two log-mel vectors after removing gain+scale (mean/std
    normalize) so it reflects spectral SHAPE (timbre), not loudness."""
    def shape(v):
        v = v - np.nanmean(v)
        s = np.nanstd(v) or 1.0
        return v / s
    a, b = shape(a), shape(b)
    return float(np.sqrt(np.nanmean((a - b) ** 2)))
