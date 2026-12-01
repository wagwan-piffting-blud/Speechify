#!/usr/bin/env python3
"""Match one source bank's spectrum to another's, inside a mixed corpus.

⭐ WHY. `vb_bandsplit` measured the crys corpus as two banks with different
bandwidth: AT&T Crystal at 0.62% of energy in 3-4 kHz and a 99% rolloff of
2531 Hz, against Donna's own recordings at 0.17-0.39% and 1781-2031 Hz. The
DP alternates between them mid-sentence, so /s/ brightness changes unit to
unit -- and inconsistent sibilance is more audible than uniformly bright
sibilance.

The correction is DERIVED, not dialled: pooled long-term average spectrum of
the target bank divided by that of the source bank, smoothed in log frequency,
normalised to 0 dB where the two already agree.

⚠ ZERO PHASE, BY FFT. Every alignment in this corpus -- TextGrid, .sp, .seg,
.f0 -- is in the audio's own time base, so a filter with group delay would
slide every unit boundary against its label. An odd-length linear-phase FIR
would need its delay trimmed exactly; `filtfilt` would square the response.
Multiplying the padded spectrum is exact and has no delay at all.

⚠ Sidecars are HARDLINKED, never rewritten. `.fe`, `.sp`, `.lab` and `.txt`
are timing and text, unaffected by EQ; `.f0` is a pitch track, and EQ does not
move pitch. Writing them again would risk clobbering the shipped tree through
a link ([[feedback_pristine_vendor_voice_dirs]]).

    py vb_bandmatch.py --dir /home/wags/ctmp/crys_audio --out /home/wags/ctmp/crysbm_audio \\
        --src-prefix crys_ --max-cut 12
"""
import argparse
import os
import shutil
import sys
import wave

import numpy as np

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

NFFT = 512          # 64 ms at 8 kHz: fine enough for a tilt, coarse enough
                    # that the curve is not fitting individual formants


def read_wav(path):
    with wave.open(path, "rb") as w:
        sw, ch, sr = w.getsampwidth(), w.getnchannels(), w.getframerate()
        pcm = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")
    if ch > 1:
        pcm = pcm.reshape(-1, ch).mean(axis=1)
    return sr, sw, ch, pcm.astype(np.float64)


def write_wav(path, sr, pcm16):
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm16.astype("<i2").tobytes())


def ltas(paths, nfft=NFFT):
    """Pooled long-term average spectrum over speech frames only."""
    acc = np.zeros(nfft // 2 + 1)
    used = 0
    sr0 = 0
    for p in paths:
        try:
            sr, _sw, _ch, x = read_wav(p)
        except Exception:
            continue
        if len(x) < nfft * 2:
            continue
        hop = nfft // 2
        n = 1 + (len(x) - nfft) // hop
        idx = np.arange(nfft)[None, :] + hop * np.arange(n)[:, None]
        fr = x[idx] * np.hanning(nfft)[None, :]
        sp = np.abs(np.fft.rfft(fr, axis=1)) ** 2
        tot = sp.sum(axis=1)
        # Speech frames only: silence would let the noise floor set the curve.
        keep = tot > np.percentile(tot, 95) / 1000.0
        if keep.sum() < 4:
            continue
        m = sp[keep].mean(axis=0)
        acc += m / max(m.sum(), 1e-20)
        used += 1
        sr0 = sr
    return (acc / used if used else acc), used, sr0


def smooth_log(freq, y_db, oct_frac=1.0 / 3.0):
    """Smooth in log frequency so the curve is a tilt, not a comb."""
    out = np.empty_like(y_db)
    f = np.maximum(freq, 1.0)
    for i, fc in enumerate(f):
        lo, hi = fc * 2 ** (-oct_frac / 2), fc * 2 ** (oct_frac / 2)
        m = (f >= lo) & (f <= hi)
        out[i] = y_db[m].mean() if m.any() else y_db[i]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--src-prefix", default="crys_",
                    help="files to FILTER; everything else is the TARGET")
    ap.add_argument("--n", type=int, default=200, help="files per LTAS")
    ap.add_argument("--max-cut", type=float, default=12.0,
                    help="dB, the most the curve may attenuate")
    ap.add_argument("--max-boost", type=float, default=0.0,
                    help="dB, the most it may boost (0 = cut only)")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    files = [f for f in sorted(os.listdir(a.dir)) if f.lower().endswith(".wav")]
    src = [f for f in files if f.startswith(a.src_prefix)]
    tgt = [f for f in files if not f.startswith(a.src_prefix)]
    print(f"  {len(src)} source file(s) to filter, {len(tgt)} target file(s)")
    if not src or not tgt:
        raise SystemExit("nothing to do")

    rng = np.random.default_rng(7)
    ssel = [src[i] for i in rng.choice(len(src), min(a.n, len(src)), replace=False)]
    tsel = [tgt[i] for i in rng.choice(len(tgt), min(a.n, len(tgt)), replace=False)]
    S, ns, sr = ltas([os.path.join(a.dir, f) for f in ssel])
    T, nt, _ = ltas([os.path.join(a.dir, f) for f in tsel])
    print(f"  LTAS from {ns} source and {nt} target files at {sr} Hz")

    freq = np.fft.rfftfreq(NFFT, 1.0 / sr)
    eps = 1e-12
    corr_db = 10.0 * np.log10((T + eps) / (S + eps))
    corr_db = smooth_log(freq, corr_db)
    # Normalise where the banks already agree: below 800 Hz they are within a
    # few tenths of a percent, and that is 92% of the energy -- anchoring
    # there keeps overall loudness put.
    anchor = (freq >= 100) & (freq <= 800)
    corr_db -= corr_db[anchor].mean()
    corr_db = np.clip(corr_db, -abs(a.max_cut), abs(a.max_boost))
    gain = 10.0 ** (corr_db / 20.0)

    print("\n  derived correction (dB, negative = cut):")
    for lo, hi in ((0, 500), (500, 1000), (1000, 1500), (1500, 2000),
                   (2000, 2500), (2500, 3000), (3000, 3500), (3500, 4001)):
        m = (freq >= lo) & (freq < hi)
        if m.any():
            print(f"    {lo:>5d}-{hi:<5d} Hz  {corr_db[m].mean():+6.2f}")
    if a.dry_run:
        return

    os.makedirs(a.out, exist_ok=True)
    peak_before = peak_after = 0.0
    n_scaled = 0
    worst_db = 0.0
    for i, f in enumerate(src):
        sr_i, _sw, _ch, x = read_wav(os.path.join(a.dir, f))
        n = len(x)
        # Pad past the impulse response so the circular wrap cannot fold the
        # tail of the file onto its head.
        pad = 1
        while pad < n + NFFT * 4:
            pad *= 2
        X = np.fft.rfft(x, pad)
        g = np.interp(np.fft.rfftfreq(pad, 1.0 / sr_i), freq, gain)
        y = np.fft.irfft(X * g, pad)[:n]
        peak_before = max(peak_before, np.abs(x).max())
        peak_after = max(peak_after, np.abs(y).max())
        # ⚠ PER-FILE HEADROOM, NOT A HARD CLIP. These recordings already sit
        # at 0.977 of full scale, so a zero-phase magnitude change pushes some
        # peaks over even though the curve only ever cuts. Clipping a sample
        # inside a fricative manufactures exactly the harshness this filter
        # exists to remove, so the file is scaled down by the smallest factor
        # that fits instead.
        pk = np.abs(y).max()
        if pk > 32767.0:
            s = 32767.0 / pk
            y *= s
            n_scaled += 1
            worst_db = min(worst_db, 20.0 * np.log10(s))
        yi = np.rint(y)
        write_wav(os.path.join(a.out, f), sr_i, yi)
        if (i + 1) % 200 == 0:
            print(f"    filtered {i + 1}/{len(src)}")
    print(f"  filtered {len(src)} file(s); peak {peak_before:.0f} -> "
          f"{peak_after:.0f}; {n_scaled} file(s) scaled for headroom, "
          f"worst {worst_db:+.2f} dB, 0 clipped")

    # Everything else travels verbatim: target wavs and EVERY sidecar.
    n_link = 0
    for f in sorted(os.listdir(a.dir)):
        if f.lower().endswith(".wav") and f.startswith(a.src_prefix):
            continue
        s, d = os.path.join(a.dir, f), os.path.join(a.out, f)
        if os.path.exists(d):
            continue
        try:
            os.link(s, d)
        except OSError:
            shutil.copy2(s, d)
        n_link += 1
    print(f"  carried {n_link} unfiltered file(s) across (hardlinked)")


if __name__ == "__main__":
    main()
