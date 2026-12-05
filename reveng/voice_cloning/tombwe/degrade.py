"""The tom8 channel: EQ -> level -> 16 kHz to 8 kHz -> G.711 mu-law -> back to 16 kHz. Signals are float, 1.0 = int16
full scale."""
import numpy as np
from scipy import signal as sg

BIAS, CLIP = 0x84, 32635


def ulaw_encode(x):
    x = np.clip(np.round(x * 32768), -32768, 32767).astype(np.int32)
    sign = np.where(x < 0, 0x80, 0)
    m = np.minimum(np.abs(x), CLIP) + BIAS
    exp = np.floor(np.log2(m)).astype(np.int32) - 7
    exp = np.clip(exp, 0, 7)
    mant = (m >> (exp + 3)) & 0x0F
    return (~(sign | (exp << 4) | mant)) & 0xFF


def ulaw_decode(u):
    u = (~u) & 0xFF
    sign, exp, mant = u & 0x80, (u >> 4) & 7, u & 0x0F
    x = (((mant << 3) + BIAS) << exp) - BIAS
    return np.where(sign, -x, x) / 32768.0


def degrade(x16, fir, gain, out_sr=16000):
    """x16 at 16 kHz -> mu-law 8 kHz (returned at out_sr: 8000 or 16000). `gain` is applied before mu-law and
    kept in the output, so the caller scales the target the same way."""
    y = sg.oaconvolve(x16, fir, mode="same") if fir is not None else np.asarray(x16, np.float64)
    y8 = sg.resample_poly(y * gain, 1, 2)
    y8 = ulaw_decode(ulaw_encode(y8))
    if out_sr == 8000:
        return y8
    return sg.resample_poly(y8, 2, 1)[:len(x16)]


_HP = sg.firwin(255, 4200, fs=16000, pass_zero=False)


def harm_prior(lr16, scale):
    """Model input + a harmonic seed above 4.2 kHz: the full-wave-rectified band-limited input (true harmonics of
    F0, pulsing with each glottal period), high-passed and scaled. Used identically in training and inference."""
    return lr16 + scale * sg.oaconvolve(np.abs(lr16), _HP, mode="same")


def ltas(x, sr, nfft=512):
    """Long-term spectrum of the loudest 40% of frames, and their RMS."""
    f, _, S = sg.stft(x, sr, nperseg=nfft, noverlap=nfft * 3 // 4)
    P = np.abs(S) ** 2
    e = P.sum(0)
    m = e > np.percentile(e, 60)
    fr = sg.stft(x, sr, nperseg=nfft, noverlap=nfft * 3 // 4)[2]
    rms = np.sqrt(np.median(np.mean(np.abs(np.fft.irfft(fr[:, m], axis=0)) ** 2, axis=0)))
    return f, P[:, m].mean(1), rms
