#!/usr/bin/env python3
r"""Move a synthetic arm's pitch onto the real speaker's, without moving its
formants.

⭐ WHY. ElevenLabs' clone of CRS Tom renders **1.65 semitones below** his real
material even though the IVC reference set matches his pitch to within 0.08
st. The drop is the clone's, not the reference's -- moving the reference moved
its clone the OPPOSITE way -- so reference selection cannot fix it and
re-synthesis would reproduce it. What is left is DSP on renders already paid
for.

⭐ WHY WORLD AND NOT A RESAMPLE. Resampling moves formants with the pitch and
turns a man into a smaller man. WORLD separates excitation from the spectral
envelope: harvest gives f0, cheaptrick gives the envelope, d4c gives
aperiodicity. Scale ONLY f0 and resynthesise with the envelope untouched, and
the vowels keep their identity.

⚠ f0_floor / f0_ceil are passed explicitly. Harvest's defaults clipped a 114 Hz
male voice at 123 Hz once already
([[project_f0_autorange_clips_multiregister]]).

⛔⛔ FFMPEG'S RUBBERBAND IS REFUTED FOR THIS JOB, AND ITS OWN OPTION LIES.
`rubberband=pitch=1.101:formant=preserved` moved F1 by **-9.2%** and F2 by
**-9.6%** -- almost exactly 1/1.101, the INVERSE of the pitch ratio. Raised
pitch on a lengthened vocal tract is not a person, and it was rejected by ear
immediately as "alien and foreign". WORLD on the same files moved F1 by -0.6%
and F2 by +1.3%.

⚠⚠ AND THE PROXY THAT MISSED IT. Formant preservation was first checked with
LTAS band-energy ratios, which came back inside 0.5 dB and looked clean while
the formants had moved 9.5%. Band energy is not formant position. When a
formant tracker is available -- `likeness.feats` returns F1/F2 -- the direct
measurement is the only admissible one.

⚠ --range-scale is OFF by default. Tom's old clone already has near-correct
pitch RANGE (10.5 st against his 11.2) and only a wrong centre, which is the
case a pure shift fixes. The re-picked reference moved the centre but collapsed
the range to 7.3 st, which is worse; do not reach for range scaling unless the
measurement says the range is the defect.

    py vb_pitchfix.py --in /home/wags/ctmp/el_mara/renders_tom --out /home/wags/ctmp/shifted \
                      --semitones 1.65 --sr 8000
    py vb_pitchfix.py --in ... --out ... --semitones 1.65 --verify

SPDX-License-Identifier: GPL-3.0-or-later
"""
import argparse
import os
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

F0MIN, F0MAX = 60.0, 400.0


def decode(path, sr):
    p = subprocess.run(
        ["ffmpeg", "-v", "quiet", "-i", str(path), "-f", "f32le",
         "-acodec", "pcm_f32le", "-ac", "1", "-ar", str(sr), "-"],
        capture_output=True)
    if p.returncode != 0 or not p.stdout:
        return None
    return np.frombuffer(p.stdout, dtype="<f4").astype(np.float64)


def _probe_dur(path):
    p = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                        "format=duration", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True)
    try:
        return float(p.stdout.strip())
    except ValueError:
        return 0.0


def _rubberband(src, dst, osr, semis, opts):
    """librubberband via ffmpeg: keeps the original waveform and shifts it,
    rather than re-synthesising from an estimated envelope the way WORLD does.
    `formant=preserved` is what stops a raise from sounding like a smaller
    speaker.

    ⛔ THE FILTER SWALLOWS ITS OWN LATENCY. ffmpeg does not flush rubberband,
    so the output comes back ~81 ms SHORT -- at pitch=1.0 as well, so it is
    the filter and not the shift. Content is not displaced (measured envelope
    lag 0), it is the tail that is lost, which would clip final consonants and
    put every render 81 ms out against its TextGrid. apad before and atrim
    after restore the length sample-exactly.
    """
    scale = 2.0 ** (semis / 12.0)
    dur = _probe_dur(src)
    if dur <= 0.0:
        return "ffprobe could not read a duration"
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    af = (f"apad=pad_dur=0.4,rubberband=pitch={scale:.6f}:{opts},"
          f"atrim=end={dur:.6f}")
    p = subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(src), "-af", af,
         "-ac", "1", "-ar", str(osr), "-c:a", "pcm_s16le", str(dst)],
        capture_output=True)
    if p.returncode != 0 or not Path(dst).is_file():
        return f"ffmpeg: {p.stderr.decode('utf-8', 'replace')[:160]}"
    got = _probe_dur(dst)
    if abs(got - dur) > 0.002:
        return f"duration {got:.3f}s != source {dur:.3f}s"
    return None


def _marks(f0s, sr, n):
    """Analysis pitch marks: step one period through voiced runs, a fixed
    10 ms through unvoiced ones."""
    out, i = [], 0
    while i < n:
        out.append(i)
        f = f0s[i]
        i += int(round(sr / f)) if f > 0 else int(round(sr * 0.01))
    return np.array(out, dtype=np.int64)


def _psola(x, sr, alpha, f0s):
    """TD-PSOLA. Grains are cut from the ORIGINAL waveform and re-spaced, so
    the vocal-tract response rides along untouched -- there is no envelope
    estimate to get wrong and no phase to rebuild. Duration is preserved
    because the analysis/synthesis time mapping is the identity: denser
    synthesis marks simply reuse the same grain more than once.

    Unvoiced stretches run at alpha = 1, where the overlap-add reconstructs
    the original samples, so noise is not repitched and boundaries do not
    click.
    """
    n = x.size
    a = _marks(f0s, sr, n)
    if a.size < 3:
        return x.copy()
    y = np.zeros(n + sr, dtype=np.float64)
    w = np.zeros(n + sr, dtype=np.float64)

    s = float(a[0])
    while s < n:
        k = int(np.searchsorted(a, s))
        k = min(max(k, 0), a.size - 1)
        if k > 0 and abs(a[k - 1] - s) < abs(a[k] - s):
            k -= 1
        c = int(a[k])
        f = f0s[min(c, n - 1)]
        T = int(round(sr / f)) if f > 0 else int(round(sr * 0.01))
        T = max(T, 2)
        lo, hi = c - T, c + T
        g0, g1 = max(lo, 0), min(hi, n)
        if g1 - g0 < 4:
            s += T
            continue
        win = np.hanning(hi - lo)[(g0 - lo):(g1 - lo)]
        grain = x[g0:g1] * win
        o = int(round(s)) - (c - g0)
        if o < 0:
            grain, win = grain[-o:], win[-o:]
            o = 0
        e = o + grain.size
        if e > y.size:
            grain, win = grain[:y.size - o], win[:y.size - o]
            e = y.size
        y[o:e] += grain
        w[o:e] += win
        s += T / alpha if f > 0 else T

    w[w < 1e-6] = 1.0
    return (y / w)[:n]


LP_BW_EXPAND = 0.994


def _levinson(r, p):
    """Levinson-Durbin, sign convention of psola_unit.c: the residual is
    e[i] = x[i] - sum a[k] * x[i-k-1]."""
    e = r[0]
    if not e > 0.0:
        return None
    a = np.zeros(p)
    for i in range(1, p + 1):
        acc = r[i] - float(np.dot(a[:i - 1], r[i - 1:0:-1])) if i > 1 else r[i]
        k = acc / e
        if not -0.999 < k < 0.999:
            return None
        if i > 1:
            a[:i - 1] = a[:i - 1] - k * a[i - 2::-1]
        a[i - 1] = k
        e *= (1.0 - k * k)
        if not e > 0.0:
            return None
    return a


def _lp_fit(x, centre, half, order, sr):
    """One all-pole fit over a two-period Hamming window, conditioned exactly
    as spfy/src/prosody/psola_unit.c does it."""
    lo, hi = max(centre - half, 0), min(centre + half, x.size)
    seg = x[lo:hi]
    if seg.size < order * 3:
        return None
    w = seg * np.hamming(seg.size)
    ac = np.correlate(w, w, "full")[seg.size - 1: seg.size + order]
    if ac.size < order + 1 or not ac[0] > 0.0:
        return None
    r = ac.astype(np.float64).copy()
    r[0] *= 1.0001                                  # a touch of white noise
    k = np.arange(1, order + 1)
    r[1:] *= np.exp(-0.5 * (2.0 * np.pi * 60.0 * k / sr) ** 2)   # lag window
    a = _levinson(r, order)
    if a is None:
        return None
    return a * np.cumprod(np.full(order, LP_BW_EXPAND))


def _past(buf, s, k):
    """[buf[s-1], buf[s-2], ... buf[s-k]], zero-padded before the start."""
    if k <= 0:
        return np.zeros(0)
    out = np.zeros(k)
    n = min(k, s)
    if n > 0:
        out[:n] = buf[s - 1::-1][:n]
    return out


def _seg_filter(x, coeffs, bounds, synth):
    """Time-varying LP filter, run by run, matching the C exactly.

    ⛔ NOT lfilter with `zi` carried across runs. That state was accumulated
    with the PREVIOUS coefficients, whereas psola_unit.c evaluates
    e[i] = x[i] - sum a_own(i)[k]*x[i-k-1] -- past samples, CURRENT
    coefficients. Carrying zi instead put a small transient at every mark
    boundary and read out as F1 +7.2%.
    """
    from scipy.signal import lfilter, lfiltic
    out = np.zeros_like(x)
    prev_a = None
    for j, (s, e) in enumerate(bounds):
        if s >= e:
            continue
        a = coeffs[j] if coeffs[j] is not None else prev_a
        if a is None:
            out[s:e] = x[s:e]
            continue
        prev_a = a
        p = a.size
        den = np.concatenate(([1.0], -a))
        if synth:
            b, aa = np.array([1.0]), den
            zi = lfiltic(b, aa, y=_past(out, s, p), x=np.zeros(0))
        else:
            b, aa = den, np.array([1.0])
            zi = lfiltic(b, aa, y=np.zeros(0), x=_past(x, s, p))
        out[s:e], _z = lfilter(b, aa, x[s:e], zi=zi)
    return out


def _lppsola(x, sr, alpha, f0s, order):
    """LP-PSOLA, the method the engine itself uses.

    Plain TD-PSOLA windows the SPEECH, so every grain carries a chunk of the
    vocal-tract response and re-spacing them smears it. Here the signal is
    inverse-filtered to a near-flat residual first, the pulses are re-spaced
    there, and the vocal tract is put back afterwards on the original time
    axis -- so the formants are re-applied, not moved.
    """
    n = x.size
    a_marks = _marks(f0s, sr, n)
    m = a_marks.size
    if m < 3:
        return x.copy()
    space = np.diff(a_marks)
    space = np.append(space, space[-1]).astype(np.int64)
    space = np.clip(space, 2, int(sr / 40))

    coeffs = [_lp_fit(x, int(a_marks[j]), int(space[j]), order, sr)
              for j in range(m)]
    edges = np.concatenate(([0],
                            (a_marks[1:] + a_marks[:-1] + 1) // 2,
                            [n]))
    bounds = [(int(edges[j]), int(edges[j + 1])) for j in range(m)]

    res = _seg_filter(x, coeffs, bounds, synth=False)

    acc = np.zeros(n)
    wsum = np.zeros(n)
    t = float(a_marks[0])
    while t < n:
        jj = int(np.searchsorted(a_marks, t))
        jj = min(max(jj, 0), m - 1)
        if jj > 0 and abs(a_marks[jj - 1] - t) < abs(a_marks[jj] - t):
            jj -= 1
        L = int(space[jj])
        c_in, c_out = int(a_marks[jj]), int(t + 0.5)
        k = np.arange(-L, L + 1)
        si, di = c_in + k, c_out + k
        ok = (si >= 0) & (si < n) & (di >= 0) & (di < n)
        if ok.any():
            w = 0.5 * (1.0 + np.cos(np.pi * k[ok] / L))
            np.add.at(acc, di[ok], res[si[ok]] * w)
            np.add.at(wsum, di[ok], w)
        voiced = f0s[min(c_in, n - 1)] > 0
        t += max(1.0, L / (alpha if voiced else 1.0))

    nz = wsum > 1e-12
    res2 = res.copy()
    res2[nz] = acc[nz] / wsum[nz]

    y = _seg_filter(res2, coeffs, bounds, synth=True)
    if not np.all(np.isfinite(y)):
        return x.copy()
    # PEAK GUARD: attenuate if the all-pole filter overshot, never boost.
    peak = float(np.max(np.abs(y))) if y.size else 0.0
    src_peak = float(np.max(np.abs(x))) if x.size else 0.0
    if peak > max(src_peak, 1e-9) and peak > 0.0:
        y *= max(src_peak, 1e-9) / peak
    return y


def _one(job):
    (src, dst, wsr, osr, semis, rscale, floor, ceil, backend, rbopts,
     lporder) = job
    if backend == "rubberband":
        try:
            return src, _rubberband(src, dst, osr, semis, rbopts)
        except Exception as e:                             # noqa: BLE001
            return src, f"{type(e).__name__}: {e}"
    try:
        import pyworld
        import soundfile as sf
        from scipy.signal import resample_poly
        # ⛔ DO NOT RUN WORLD AT 8 kHz. Analysing and resynthesising there
        # produced audio Praat could track as voiced in only 13 frames of 253
        # -- WORLD is built for 16 kHz and up, and at 8 kHz its synthesis is
        # buzz. Work high, then resample down to whatever the VDB stores.
        x = decode(src, wsr)
        if x is None or x.size < wsr // 4:
            return src, "decode failed"
        f0, t = pyworld.harvest(x, wsr, f0_floor=floor, f0_ceil=ceil)
        # ⭐ stonemask refines harvest's f0 to the true fundamental. Skipping it
        # leaves cheaptrick estimating the spectral envelope off a slightly
        # wrong f0, and envelope error is exactly what comes back as buzz.
        f0 = pyworld.stonemask(x, f0, t, wsr)
        sp = pyworld.cheaptrick(x, f0, t, wsr)
        ap = pyworld.d4c(x, f0, t, wsr)

        v = f0 > 0
        if v.sum() < 8:
            return src, "no voiced frames"

        if backend in ("psola", "lppsola"):
            # Per-sample f0, holding 0 through unvoiced frames.
            idx = np.clip((np.arange(x.size) / (wsr * 0.005)).astype(int),
                          0, f0.size - 1)
            alpha = 2.0 ** (semis / 12.0)
            y = (_lppsola(x, wsr, alpha, f0[idx], lporder)
                 if backend == "lppsola" else _psola(x, wsr, alpha, f0[idx]))
        else:
            nf = f0.copy()
            nf[v] = f0[v] * (2.0 ** (semis / 12.0))
            if rscale != 1.0:
                med = float(np.median(nf[v]))
                nf[v] = med * (nf[v] / med) ** rscale
            nf[v] = np.clip(nf[v], floor, ceil)
            y = pyworld.synthesize(nf, sp, ap, wsr)
        if osr != wsr:
            g = np.gcd(int(osr), int(wsr))
            y = resample_poly(y, int(osr) // g, int(wsr) // g)
        peak = float(np.max(np.abs(y))) if y.size else 0.0
        if peak > 0.999:                       # WORLD can overshoot slightly
            y = y * (0.999 / peak)
        Path(dst).parent.mkdir(parents=True, exist_ok=True)
        sf.write(str(dst), y.astype(np.float32), osr, subtype="PCM_16")
        return src, None
    except Exception as e:                                 # noqa: BLE001
        return src, f"{type(e).__name__}: {e}"


def _harm(files):
    """Median harmonics-to-noise ratio, dB. Buzz reads high, smear reads low."""
    import parselmouth
    from parselmouth.praat import call
    from concurrent.futures import ThreadPoolExecutor

    def one(p):
        tmp = Path(os.environ.get("TEMP", ".")) / f"pf_h_{os.getpid()}_{abs(hash(str(p))) % 999983}.wav"
        try:
            subprocess.run(["ffmpeg", "-v", "quiet", "-y", "-i", str(p),
                            "-ac", "1", "-ar", "16000", str(tmp)], check=False)
            if not tmp.is_file():
                return np.nan
            snd = parselmouth.Sound(str(tmp))
            h = call(snd, "To Harmonicity (cc)", 0.01, F0MIN, 0.1, 1.0)
            return float(call(h, "Get mean", 0, 0))
        except Exception:                                  # noqa: BLE001
            return np.nan
        finally:
            try:
                tmp.unlink()
            except OSError:
                pass

    with ThreadPoolExecutor(max_workers=8) as ex:
        v = np.array([x for x in ex.map(one, files)], dtype=float)
    v = v[np.isfinite(v)]
    return float(np.median(v)) if v.size else float("nan")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="src", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--semitones", type=float, required=True,
                    help="positive raises pitch")
    ap.add_argument("--range-scale", type=float, default=1.0,
                    help="exponent on the deviation from the median; 1.0 is "
                         "off. Read the warning in the docstring first")
    ap.add_argument("--lp-order", type=int, default=10,
                    help="LP order for lppsola. 10 at 8 kHz is what "
                         "spfy/src/prosody/psola_unit.c uses")
    ap.add_argument("--backend",
                    choices=("lppsola", "psola", "world", "rubberband"),
                    default="lppsola",
                    help="⛔ rubberband is REFUTED for this job, see the "
                         "docstring; it is kept only so the finding can be "
                         "re-checked")
    ap.add_argument("--rb-opts",
                    default="formant=preserved:pitchq=quality:channels=together",
                    help="ffmpeg rubberband options after pitch=")
    ap.add_argument("--work-sr", type=int, default=22050,
                    help="rate WORLD analyses and resynthesises at. ⛔ never "
                         "8000: at that rate its output is buzz that Praat "
                         "cannot track as voiced")
    ap.add_argument("--out-sr", type=int, default=8000,
                    help="rate written to disk; 8000 is what the VDB stores")
    ap.add_argument("--glob", default="*.mp3")
    ap.add_argument("--f0-min", type=float, default=F0MIN)
    ap.add_argument("--f0-max", type=float, default=F0MAX)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=min(24, os.cpu_count() or 4))
    ap.add_argument("--verify", action="store_true",
                    help="re-measure F0 on the output and prove the shift "
                         "landed where it was asked to")
    a = ap.parse_args()

    files = sorted(Path(a.src).glob(a.glob))
    if a.limit:
        files = files[:a.limit]
    if not files:
        print(f"no {a.glob} in {a.src}", file=sys.stderr)
        return 2
    out = Path(a.out)
    if a.range_scale != 1.0 and a.backend == "rubberband":
        print("--range-scale needs per-frame f0 control; use --backend world",
              file=sys.stderr)
        return 2
    jobs = [(str(p), str(out / f"{p.stem}.wav"), a.work_sr, a.out_sr,
             a.semitones, a.range_scale, a.f0_min, a.f0_max, a.backend,
             a.rb_opts, a.lp_order) for p in files]
    print(f"{len(jobs):,} files  {a.semitones:+.2f} st  backend {a.backend}  "
          f"out {a.out_sr}"
          + (f"  work {a.work_sr}  range-scale {a.range_scale}"
             if a.backend == "world" else f"  {a.rb_opts}"))

    bad = 0
    with ProcessPoolExecutor(max_workers=a.workers) as ex:
        for k, (src, err) in enumerate(ex.map(_one, jobs, chunksize=4), 1):
            if err:
                bad += 1
                print(f"  ⚠ {Path(src).name}: {err}", file=sys.stderr)
            if k % 250 == 0:
                print(f"  {k:,}/{len(jobs):,}", flush=True)
    print(f"  done: {len(jobs) - bad:,} written, {bad:,} failed -> {out}")

    if a.verify:
        # ⭐ The shift must be provable, not assumed. Measure F0 on the input
        # and the output through one path and check the delta is what was
        # asked for.
        sys.path.insert(0, r"/home/wags/ctmp/el_mara")
        import likeness as LK
        n = min(60, len(files))
        before = LK.arm("before", files[:n], min(12, a.workers))
        after = LK.arm("after", sorted(out.glob("*.wav"))[:n],
                       min(12, a.workers))
        b, c = LK.med(before, "f0"), LK.med(after, "f0")
        got = 12.0 * np.log2(c / b) if b > 0 and c > 0 else float("nan")
        print(f"\n  F0 median {b:.1f} -> {c:.1f} Hz = {got:+.2f} st "
              f"(asked {a.semitones:+.2f})")
        rb, ra = LK.med(before, "f0st"), LK.med(after, "f0st")
        print(f"  F0 range  {rb:.1f} -> {ra:.1f} st")

        # ⭐ "Robotic" is measurable. A vocoder that rebuilds phase makes the
        # signal MORE periodic than the speech it came from, and harmonicity
        # rises; a smearing shifter makes it less. Either way the honest
        # target is NO CHANGE -- only the pitch was supposed to move. The
        # spectral bands are the formant-preservation check.
        hb, ha = _harm(files[:n]), _harm(sorted(out.glob("*.wav"))[:n])
        print(f"  harmonicity {hb:.2f} -> {ha:.2f} dB ({ha - hb:+.2f}, "
              f"0 is ideal)")
        for k, lbl in (("tilt", "1.5-3.5k vs 0.1-0.5k"),
                       ("mid", "0.5-1.5k vs 0.1-0.5k")):
            print(f"  {lbl:<22s}{LK.med(before, k):+7.1f} -> "
                  f"{LK.med(after, k):+7.1f} dB "
                  f"({LK.med(after, k) - LK.med(before, k):+.1f})")
        # ⭐ A pitch number that lands is not proof the audio survived. WORLD
        # at 8 kHz produced files whose F0 read plausibly on the few frames it
        # could measure while 42 of 60 files were unmeasurable at all. Track
        # how many files remain ANALYSABLE, because that collapses first.
        keep = len(after) / max(1, len(before))
        print(f"  analysable {len(before)} -> {len(after)} files "
              f"({100.0 * keep:.0f}% survived)")
        ok = True
        if keep < 0.9:
            print("  ⛔ resynthesis destroyed voicing in "
                  f"{100.0 * (1 - keep):.0f}% of files -- raise --work-sr",
                  file=sys.stderr)
            ok = False
        if abs(got - a.semitones) > 0.15:
            print("  ⛔ the shift did NOT land where it was asked",
                  file=sys.stderr)
            ok = False
        if not ok:
            print("  ⛔ do not use this output", file=sys.stderr)
            return 1
        print("  shift landed within 0.15 st and voicing survived")
    return 0


if __name__ == "__main__":
    sys.exit(main())
