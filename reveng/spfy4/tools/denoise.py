#!/usr/bin/env python3
"""
Spectral-subtraction denoise to 'punch through' NWR broadcast noise on v4 clips,
so the underlying synthesis (incl. doubled vowels the ear hears but LPC misses on
the raw broadcast) is clearer for both listening and formant analysis.

Noise spectrum = median magnitude of the quietest frames; subtract (over-factor)
with a spectral floor to limit musical noise. Analysis venv:
    /home/wags/.venvs/speechify/bin/python denoise.py <in.wav> <out.wav> [over] [floor]
"""
import sys

import numpy as np
import soundfile as sf

import config
import features as F


def denoise(x, sr, n_fft=512, hop=128, over=1.6, floor=0.10):
    win = np.hanning(n_fft)
    n = 1 + max(0, (len(x) - n_fft) // hop)
    S = np.array([np.fft.rfft(x[i * hop:i * hop + n_fft] * win) for i in range(n)])
    mag, ph = np.abs(S), np.angle(S)
    e = mag.sum(1)
    quiet = mag[e <= np.percentile(e, 15)]
    noise = np.median(quiet, axis=0) if len(quiet) else np.zeros(mag.shape[1])
    clean = np.maximum(mag - over * noise[None, :], floor * mag)
    Sc = clean * np.exp(1j * ph)
    y = np.zeros(len(x) + n_fft)
    wsum = np.zeros(len(x) + n_fft)
    for i in range(n):
        seg = np.fft.irfft(Sc[i], n_fft) * win
        y[i * hop:i * hop + n_fft] += seg
        wsum[i * hop:i * hop + n_fft] += win ** 2
    return y[:len(x)] / np.maximum(wsum[:len(x)], 1e-6)


def main():
    inp, outp = sys.argv[1], sys.argv[2]
    over = float(sys.argv[3]) if len(sys.argv) > 3 else 1.6
    floor = float(sys.argv[4]) if len(sys.argv) > 4 else 0.10
    x, sr = F.load_mono(inp, config.ANALYSIS_SR)
    y = denoise(x, sr, over=over, floor=floor)
    pk = np.abs(y).max() or 1.0
    sf.write(outp, (0.95 * y / pk).astype(np.float32), sr, subtype="PCM_16")
    print(f"denoised (over={over}, floor={floor}) -> {outp}")


if __name__ == "__main__":
    main()
