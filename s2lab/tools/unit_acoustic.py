#!/usr/bin/env python3
"""Per-unit acoustic summary of an inventory, for typicality tests (how far is a unit from the centre of its class
or context cluster?).

    MTCUF_DATA=/home/wags/Documents/mtcuf/data          python unit_acoustic.py OUT.npy     # Tom (tom8)
    MTCUF_DATA=/home/wags/Documents/mtcuf/data_crystal  python unit_acoustic.py OUT.npy     # Crystal

Reads mtcuf's prepared inventory (tom8.f32 = 8 kHz float32 audio, units.bin = start / length / label per unit; unit
ids are the voice's own). Writes float32 (n_units, 15): MFCC c0..c12 averaged over the unit (25 ms Hamming frames
every 5 ms, 20 mel bands 100-3800 Hz), log duration in samples, and the c0..c12 change from the unit's first half
to its second half reduced to one number (RMS). Units with no audio are NaN."""
import sys
from pathlib import Path

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

sys.path.insert(0, "/home/wags/Documents/mtcuf")
from mtcuf import paths, voicedb  # noqa: E402

SR, WIN, HOP, NFFT, NMEL, NCEP = 8000, 200, 40, 256, 20, 13


def mel_bank():
    mel = lambda f: 2595 * np.log10(1 + f / 700)  # noqa: E731
    inv = lambda m: 700 * (10 ** (m / 2595) - 1)  # noqa: E731
    pts = inv(np.linspace(mel(100), mel(3800), NMEL + 2))
    bins = np.fft.rfftfreq(NFFT, 1 / SR)
    fb = np.zeros((NMEL, len(bins)), np.float32)
    for m in range(NMEL):
        lo, c, hi = pts[m], pts[m + 1], pts[m + 2]
        fb[m] = np.clip(np.minimum((bins - lo) / (c - lo), (hi - bins) / (hi - c)), 0, None)
    return fb


def main():
    out = Path(sys.argv[1])
    st, du, _, _ = voicedb.units()
    x = np.memmap(paths.TOM8, np.float32, "r")
    frames = sliding_window_view(x, WIN)[::HOP]
    nf = len(frames)
    fb = mel_bank()
    dct = np.cos(np.pi / NMEL * (np.arange(NMEL) + 0.5)[None, :] * np.arange(NCEP)[:, None]).astype(np.float32)
    win = np.hamming(WIN).astype(np.float32)
    cep = np.empty((nf, NCEP), np.float32)
    for a in range(0, nf, 200_000):
        spec = np.abs(np.fft.rfft(frames[a:a + 200_000] * win, NFFT, axis=1)).astype(np.float32) ** 2
        cep[a:a + 200_000] = np.log(spec @ fb.T + 1e-10) @ dct.T
    cs = np.vstack([np.zeros((1, NCEP)), np.cumsum(cep, axis=0, dtype=np.float64)])

    def span(s0, s1):
        a = np.clip(np.ceil((s0 - WIN // 2) / HOP).astype(np.int64), 0, nf - 1)
        b = np.clip(np.ceil((s1 - WIN // 2) / HOP).astype(np.int64), 0, nf)
        b = np.maximum(b, a + 1)
        return (cs[b] - cs[a]) / (b - a)[:, None]

    ok = (st >= 0) & (du > 0) & (st + du <= len(x))
    s, d = st[ok].astype(np.int64), du[ok].astype(np.int64)
    mean = span(s, s + d)
    delta = np.sqrt(np.mean((span(s + d // 2, s + d) - span(s, s + d // 2)) ** 2, axis=1))
    feats = np.full((len(st), NCEP + 2), np.nan, np.float32)
    feats[ok, :NCEP] = mean
    feats[ok, NCEP] = np.log(d)
    feats[ok, NCEP + 1] = delta
    np.save(out, feats)
    print(f"{out}: {int(ok.sum())} of {len(st)} units, {nf} frames")


if __name__ == "__main__":
    main()
