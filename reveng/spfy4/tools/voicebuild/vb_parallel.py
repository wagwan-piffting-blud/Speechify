#!/usr/bin/env python3
"""Render a real recording's OWN text and compare the two, frame by frame.

⭐ THE POINT: this is the only measurement in the kit with a per-frame GROUND
TRUTH. Every other instrument compares our render to a statistic -- jill's
median seam size, a pool count, a duration percentile -- and a statistic cannot
say "here, at 4.31 s, the voice stops sounding like her". Her own recording of
the same sentence can.

The engine is byte-identical to vendor Speechify on every SpeechWorks voice we
hold, so nothing the engine does is on trial. What is on trial is the audio our
VDB hands it.

Two regimes, and the difference between them is the whole decomposition:

  IN-CORPUS   the recording is in the build. The DP is free to reassemble the
              sentence out of the very recording it came from, so selection is
              working under the easiest conditions it will ever see. Whatever
              distance remains is NOT selection and NOT joins -- it is what
              storage, levelling, unit cutting and duration targeting do to her
              audio.
  HELD-OUT    the recording was dropped from the build. The same comparison now
              includes what selection costs. HELD-OUT minus IN-CORPUS is the
              price of selection, measured in the same units.

⛔ A DISTANCE MEANS NOTHING WITHOUT ITS SCALE, so every run prints three:

  floor    her recording against a u-law round-trip of ITSELF. This is the
           storage path alone and it is the best any build could ever do.
  ours     the arm under test.
  ceiling  her recording against a DIFFERENT recording, aligned the same way.
           Two takes of unrelated text in the same voice -- the distance when
           the words are wrong but the speaker is right.

If `ours` sits on the floor the audio is as good as the source and the percept
is elsewhere. If it sits near the ceiling the metric is not discriminating and
should be discarded rather than reported.

    py vb_parallel.py --voice /home/wags/ctmp/crsmara_st2Cd --stems 12
"""
import argparse
import os
import subprocess
import sys
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)
from vb_stemclass import stem_is_synth  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

SYNTH = r"/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth"
AUDIO = (r"/home/wags/Documents/Speechify/reveng/en-US/donnast2"
         r"/output/audio")
SR = 8000
NFFT = 256
HOP = 80
NMEL = 24
NCEP = 13


# --------------------------------------------------------------------------
# signal
# --------------------------------------------------------------------------
def read_wav(p):
    w = wave.open(str(p))
    n, sw, sr = w.getnframes(), w.getsampwidth(), w.getframerate()
    x = np.frombuffer(w.readframes(n), dtype=np.int16).astype(np.float64)
    if w.getnchannels() > 1:
        x = x.reshape(-1, w.getnchannels()).mean(axis=1)
    return x / 32768.0, sr


def ulaw_roundtrip(x):
    """The storage path: 16-bit linear -> 8-bit u-law -> 16-bit linear."""
    MU = 255.0
    s = np.sign(x)
    y = s * np.log1p(MU * np.minimum(np.abs(x), 1.0)) / np.log1p(MU)
    q = np.round((y + 1.0) * 127.5)
    q = np.clip(q, 0, 255)
    y2 = q / 127.5 - 1.0
    return np.sign(y2) * ((1.0 + MU) ** np.abs(y2) - 1.0) / MU


def _melbank():
    def hz2mel(f):
        return 2595.0 * np.log10(1.0 + f / 700.0)

    def mel2hz(m):
        return 700.0 * (10.0 ** (m / 2595.0) - 1.0)

    lo, hi = hz2mel(60.0), hz2mel(SR / 2.0)
    pts = mel2hz(np.linspace(lo, hi, NMEL + 2))
    bins = np.floor((NFFT + 1) * pts / SR).astype(int)
    fb = np.zeros((NMEL, NFFT // 2 + 1))
    for m in range(1, NMEL + 1):
        a, b, c = bins[m - 1], bins[m], bins[m + 1]
        if b == a:
            b = a + 1
        if c == b:
            c = b + 1
        fb[m - 1, a:b] = (np.arange(a, b) - a) / float(b - a)
        fb[m - 1, b:c] = (c - np.arange(b, c)) / float(c - b)
    return fb


FB = _melbank()
DCT = np.cos(np.pi / NMEL * (np.arange(NMEL) + 0.5)[None, :]
             * np.arange(NCEP)[:, None])


def mfcc(x):
    if len(x) < NFFT:
        return np.zeros((0, NCEP)), np.zeros(0)
    n = 1 + (len(x) - NFFT) // HOP
    idx = np.arange(NFFT)[None, :] + HOP * np.arange(n)[:, None]
    fr = x[idx] * np.hamming(NFFT)[None, :]
    p = np.abs(np.fft.rfft(fr, axis=1)) ** 2
    e = FB @ p.T
    lg = np.log(np.maximum(e, 1e-12))
    c = (DCT @ lg).T
    return c, np.log(np.maximum(p.sum(axis=1), 1e-12))


def f0_track(x):
    """Autocorrelation F0 per HOP frame; 0 where unvoiced."""
    win = 320
    lo, hi = int(SR / 320.0), int(SR / 70.0)
    if len(x) < win:
        return np.zeros(0)
    n = 1 + (len(x) - win) // HOP
    idx = np.arange(win)[None, :] + HOP * np.arange(n)[:, None]
    fr = x[idx]
    fr = fr - fr.mean(axis=1, keepdims=True)
    nf = 1 << (2 * win - 1).bit_length()
    F = np.fft.rfft(fr, nf, axis=1)
    ac = np.fft.irfft(F * np.conj(F), nf, axis=1)[:, :hi + 1]
    z = ac[:, :1]
    ac = ac / np.where(z <= 0, 1.0, z)
    seg = ac[:, lo:hi + 1]
    k = np.argmax(seg, axis=1)
    peak = seg[np.arange(seg.shape[0]), k]
    f0 = SR / (lo + k).astype(float)
    f0[peak <= 0.35] = 0.0
    return f0


# --------------------------------------------------------------------------
# alignment
# --------------------------------------------------------------------------
def dtw_band(A, B, band):
    """Sakoe-Chiba banded DTW. Returns (path_a, path_b, mean_cost)."""
    n, m = len(A), len(B)
    if n == 0 or m == 0:
        return np.zeros(0, int), np.zeros(0, int), float("nan")
    An = A / (np.linalg.norm(A, axis=1, keepdims=True) + 1e-9)
    Bn = B / (np.linalg.norm(B, axis=1, keepdims=True) + 1e-9)
    INF = 1e18
    prev = np.full(m + 1, INF)
    prev[0] = 0.0
    ptr = np.zeros((n, m), dtype=np.uint8)
    slope = m / float(n)
    for i in range(n):
        c = 1.0 - Bn @ An[i]
        centre = int(i * slope)
        j0 = max(0, centre - band)
        j1 = min(m, centre + band + 1)
        cur = np.full(m + 1, INF)
        for j in range(j0, j1):
            d = c[j]
            a, b, dg = cur[j], prev[j + 1], prev[j]
            if dg <= a and dg <= b:
                cur[j + 1] = dg + d
                ptr[i, j] = 0
            elif a <= b:
                cur[j + 1] = a + d
                ptr[i, j] = 1
            else:
                cur[j + 1] = b + d
                ptr[i, j] = 2
        prev = cur
    total = prev[m]
    i, j = n - 1, m - 1
    pa, pb = [], []
    while i >= 0 and j >= 0:
        pa.append(i)
        pb.append(j)
        t = ptr[i, j]
        if t == 0:
            i -= 1
            j -= 1
        elif t == 1:
            j -= 1
        else:
            i -= 1
    pa.reverse()
    pb.reverse()
    return (np.array(pa), np.array(pb),
            float(total) / max(len(pa), 1) if total < INF else float("nan"))


def compare(ref, hyp, band=250):
    """Cepstral distance and F0 agreement between two 8 kHz signals."""
    A, _ = mfcc(ref)
    B, _ = mfcc(hyp)
    if len(A) < 8 or len(B) < 8:
        return None
    pa, pb, cost = dtw_band(A[:, 1:], B[:, 1:], band)
    d = np.linalg.norm(A[pa, 1:] - B[pb, 1:], axis=1)
    fa, fb = f0_track(ref), f0_track(hyp)
    ka = np.clip(pa, 0, len(fa) - 1)
    kb = np.clip(pb, 0, len(fb) - 1)
    both = (fa[ka] > 0) & (fb[kb] > 0)
    if both.sum() >= 20:
        st = 12.0 * np.log2(fb[kb][both] / fa[ka][both])
        st -= np.median(st)                 # register cancels; SHAPE is judged
        f0_med = float(np.median(np.abs(st)))
        f0_p90 = float(np.percentile(np.abs(st), 90))
        vr = float(((fa[ka] > 0) == (fb[kb] > 0)).mean())
    else:
        f0_med = f0_p90 = float("nan")
        vr = float("nan")
    return {"cost": cost, "cep_med": float(np.median(d)),
            "cep_p90": float(np.percentile(d, 90)),
            "f0_med_st": f0_med, "f0_p90_st": f0_p90, "voice_agree": vr,
            "pa": pa, "pb": pb, "d": d}


# --------------------------------------------------------------------------
def render(voice, stem, text, out_dir):
    vd = Path(voice)
    vs = sorted(vd.glob("*.vin"))[0].stem
    tf = out_dir / f"{stem}.txt"
    wf = out_dir / f"{stem}__render.wav"
    tf.write_text(text, encoding="utf-8")
    r = subprocess.run([SYNTH, str(vd / f"{vs}.vin"), str(vd / f"{vs}8.vdb"),
                        str(vd / f"{vs}.vcf"), "-f", str(tf), str(wf)],
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace")
    return wf if wf.is_file() else None, r.returncode


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", required=True)
    ap.add_argument("--audio", default=AUDIO)
    ap.add_argument("--out", default=r"/home/wags/ctmp/parallel")
    ap.add_argument("--stems", type=int, default=12)
    ap.add_argument("--max-sec", type=float, default=30.0)
    ap.add_argument("--only", default=None,
                    help="comma-separated stems, overrides the picker")
    ap.add_argument("--workers", type=int, default=10)
    a = ap.parse_args()

    aud = Path(a.audio)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    if a.only:
        stems = [s.strip() for s in a.only.split(",") if s.strip()]
    else:
        cand = []
        for p in sorted(aud.glob("*.wav")):
            s = p.stem
            if stem_is_synth(s):
                continue
            w = wave.open(str(p))
            sec = w.getnframes() / float(w.getframerate())
            if sec <= a.max_sec:
                cand.append((sec, s))
        cand.sort()
        step = max(1, len(cand) // a.stems)
        stems = [s for _sec, s in cand[::step][:a.stems]]

    print(f"voice {a.voice}")
    print(f"{len(stems)} recordings, each rendered from its OWN text\n")

    def one(stem):
        txt = (aud / f"{stem}.txt").read_text(encoding="utf-8",
                                              errors="replace").strip()
        wf, rc = render(a.voice, stem, txt, out)
        return stem, wf, rc

    rendered = []
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        for stem, wf, rc in ex.map(one, stems):
            if wf is None:
                print(f"  {stem}: render failed rc={rc}")
            else:
                rendered.append((stem, wf))

    rows = []
    print(f"{'stem':<32}{'sec ref/hyp':>14}{'cep med':>9}{'p90':>7}"
          f"{'|dF0| st':>10}{'p90':>7}{'voiced%':>9}")
    for stem, wf in rendered:
        ref, _ = read_wav(aud / f"{stem}.wav")
        hyp, _ = read_wav(wf)
        r = compare(ref, hyp)
        if r is None:
            continue
        fl = compare(ref, ulaw_roundtrip(ref))
        rows.append((stem, r, fl, len(ref) / SR, len(hyp) / SR))
        print(f"{stem:<32}{len(ref) / SR:6.1f}/{len(hyp) / SR:<7.1f}"
              f"{r['cep_med']:9.3f}{r['cep_p90']:7.3f}"
              f"{r['f0_med_st']:10.2f}{r['f0_p90_st']:7.2f}"
              f"{100 * r['voice_agree']:9.1f}")

    if not rows:
        return 1

    # --- the scale ---------------------------------------------------------
    ceil = []
    for i, (stem, _r, _f, _a, _b) in enumerate(rows):
        other = rows[(i + 1) % len(rows)][0]
        if other == stem:
            continue
        ref, _ = read_wav(aud / f"{stem}.wav")
        oth, _ = read_wav(aud / f"{other}.wav")
        c = compare(ref, oth)
        if c:
            ceil.append(c)

    def col(v, k):
        return np.array([x[k] for x in v if np.isfinite(x[k])])

    ours = [r for _s, r, _f, _a, _b in rows]
    flo = [f for _s, _r, f, _a, _b in rows if f]
    print("\nSCALE -- read `ours` against BOTH ends, never alone")
    print(f"{'arm':<34}{'cep med':>9}{'|dF0| st':>10}{'voiced%':>9}")
    for tag, v in (("floor  u-law round-trip only", flo),
                   ("OURS   render vs her own take", ours),
                   ("ceiling  her vs a DIFFERENT take", ceil)):
        if not v:
            continue
        print(f"{tag:<34}{np.median(col(v, 'cep_med')):9.3f}"
              f"{np.median(col(v, 'f0_med_st')):10.2f}"
              f"{100 * np.median(col(v, 'voice_agree')):9.1f}")

    dur = np.array([b / max(a_, 1e-9) for _s, _r, _f, a_, b in rows])
    print(f"\nrender/original duration ratio: med {np.median(dur):.3f}  "
          f"min {dur.min():.3f}  max {dur.max():.3f}")
    print(f"\naudio in {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
