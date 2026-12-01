"""Can averaging N encoded copies recover the SOURCE audio?  (positive control)

[[reference_noise_is_not_the_mechanism]] closed waveform self-matching between
two encoded recordings, and named averaging as the replacement: S4 *is*
concatenative, so a repeated phrase must share underlying audio; codec artefacts
are independent per recording; align N instances and they fall as 1/sqrt(N)
while the units reinforce.

⚠⚠ THAT ARGUMENT HAS A HOLE, AND IT MUST BE TESTED BEFORE ANY REAL DATA.

"Independent per recording" is an ASSUMPTION, not a measurement. Our target
phrase is UTTERANCE-INITIAL: every CRS file starts with the carrier at sample 0.
Same encoder, same settings, same samples, same frame grid => the leading frames
may be near-identical BITSTREAMS. Correlated artefacts do not average away, and
1/sqrt(N) would be a fiction. Running this on real audio first would produce a
number either way and no way to tell which.

So: build the same situation from material where the answer is known exactly.
Render clean sources, push each through the genuine LAME 3.92 N times inside
DIFFERENT containers, average, and measure against the source we started from.

## The two container conditions -- deliberately both

    aligned    source at sample 0, different filler after it.
               Mirrors "every file starts with the carrier". The bit reservoir
               and the psychoacoustic lookahead are the only things that differ.
    jittered   random lead-in silence before the source.
               Mirrors "files have variable lead-in". Frame grid differs, so
               artefacts should be much closer to independent.

Which one the real files resemble is unknown, so bounding both costs one run and
makes the result robust to the answer.

## ⚠ THE ALIGNMENT ARM IS THE POINT

Averaging needs the copies aligned to sub-sample accuracy. On real S4 audio
there IS no clean source to align to -- only the copies themselves. So:

    oracle   align every copy to the known clean source. Not available on real
             data; it is the ceiling.
    blind    align every copy to copy 0. Exactly what real data allows.

If blind alignment fails, the ceiling is irrelevant and the plan dies here.

## PRE-REGISTERED, written before the run

    PASS   NCC(avg_N, source) rises monotonically in N under BLIND alignment
           and beats a single copy by >= 0.02 at N=16.
    FAIL   flat or falling => codec artefacts are not independent enough to
           average out, and averaging is not a route to S4's audio.
    Reported either way, never reinterpreted.

## The null that stops "averaging always helps"

Averaging correlated things raises correlation for boring reasons (it is a
smoother). So the same procedure runs on copies drawn from DIFFERENT sources.
If that also rises, the gain is the procedure, not recovery.
"""
import argparse
import concurrent.futures as cf
import json
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import office_gap as og                                        # noqa: E402

DATA = Path(__file__).resolve().parent.parent / "data"
LAME392 = Path(r"/home/wags/Documents/Speechify/examples/lame.exe")
SR = 8000
NW = 24
FRAC_STEP = 1.0 / 16.0
FRAC_SPAN = 1.0

# Sources: carrier-phrase shaped, the kind of text that actually recurs across
# CRS captures for one transmitter.
SOURCES = [
    "The forecast for the Flagstaff listening area, including Williams, "
    "Munns Park, Happy Jack, Heber and Winslow.",
    "Here is the latest National Weather Service forecast for Raleigh "
    "and vicinity.",
    "Now for the National Weather Service marine forecast for the northern "
    "Chesapeake Bay and adjoining estuaries north of North Beach.",
    "This is a radar indicated threat.",
    "The forecast for southeast Georgia.",
    "Now here is the hazardous weather outlook for central Indiana.",
    "Here is the seven day forecast for Borger and surrounding areas.",
    "The area forecast for the coastal waters.",
]

# Filler: what FOLLOWS the carrier in each capture. Different every time, which
# is what makes the encodes differ at all in the `aligned` condition.
FILLERS = [
    "Today, sunny with highs in the upper 70s. Northwest winds 10 to 15 miles "
    "per hour.",
    "Tonight, mostly clear with lows in the mid 40s. Light and variable winds.",
    "Saturday, partly cloudy with a 30 percent chance of showers and "
    "thunderstorms.",
    "Sunday, breezy and warmer with highs near 85 degrees.",
    "Monday, a chance of rain in the morning, then clearing in the afternoon.",
    "Tuesday, cooler with highs in the lower 60s and north winds 15 to 20.",
    "Wednesday, dry and mild under mostly sunny skies.",
    "Thursday, increasing clouds with a slight chance of evening showers.",
    "Areas of dense fog will develop late tonight and persist into the "
    "morning hours.",
    "A cold front will move through the region this evening bringing gusty "
    "winds.",
    "High pressure will build in behind the front for the remainder of the "
    "week.",
    "Lake wind advisory remains in effect until 8 p.m. this evening.",
    "Small craft should exercise caution on area lakes and reservoirs.",
    "Fire weather conditions will be critical across the lower elevations.",
    "Snow levels will fall to 6000 feet by late Saturday night.",
    "Travel may become difficult over the higher mountain passes.",
]


def load_wav(p):
    with wave.open(str(p), "rb") as f:
        if f.getsampwidth() != 2:
            return None
        sr, nch = f.getframerate(), f.getnchannels()
        x = np.frombuffer(f.readframes(f.getnframes()), "<i2").astype(np.float64)
    if nch > 1:
        x = x.reshape(-1, nch).mean(1)
    if sr != SR:
        from scipy import signal as sg
        x = sg.resample_poly(x, SR, sr)
    return x


def write_wav(p, x):
    y = np.clip(np.rint(x), -32768, 32767).astype("<i2")
    with wave.open(str(p), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(SR)
        f.writeframes(y.tobytes())
    return p


def chain(x, tmp, tag):
    """Through the genuine LAME 3.92 at the recordings' own settings."""
    src = tmp / f"{tag}_in.wav"
    mp3 = tmp / f"{tag}.mp3"
    out = tmp / f"{tag}_out.wav"
    write_wav(src, x)
    subprocess.run([str(LAME392), "-b", "24", "-m", "m", "--resample", "16",
                    "--quiet", str(src), str(mp3)],
                   capture_output=True, check=False)
    if not mp3.exists() or mp3.stat().st_size < 512:
        return None
    subprocess.run(["ffmpeg", "-y", "-v", "quiet", "-i", str(mp3), "-ac", "1",
                    "-ar", str(SR), str(out)], check=False)
    return load_wav(out) if out.exists() else None


def nrm(x):
    x = np.asarray(x, dtype=np.float64)
    x = x - x.mean()
    n = np.linalg.norm(x)
    return None if n < 1e-9 else x / n


def ncc(a, b):
    n = min(len(a), len(b))
    u, v = nrm(a[:n]), nrm(b[:n])
    if u is None or v is None:
        return 0.0
    return float(np.dot(u, v))


def frac_shift(x, d):
    n = len(x)
    f = np.fft.rfftfreq(n)
    return np.fft.irfft(np.fft.rfft(x) * np.exp(-2j * np.pi * f * d), n)


def frac_shift_multi(x, ds):
    """Every fractional shift in `ds` at once -> (len(ds), len(x)).

    One rfft and one batched irfft instead of one FFT pair per offset. The
    scan grid is 33 offsets and `align` tries 3 integer lags, so the scalar
    version cost 99 full-length FFT pairs per call.
    """
    n = len(x)
    f = np.fft.rfftfreq(n)
    X = np.fft.rfft(x)
    return np.fft.irfft(X[None, :] * np.exp(-2j * np.pi * np.outer(ds, f)),
                        n, axis=1)


def ncc_multi(ref, Y):
    """NCC of every row of Y against ref."""
    r = nrm(ref)
    if r is None:
        return np.full(len(Y), -2.0)
    Yc = Y - Y.mean(axis=1, keepdims=True)
    d = np.linalg.norm(Yc, axis=1)
    return (Yc @ r) / np.maximum(d, 1e-9)


def coarse_lag(ref, x):
    """Integer L maximising NORMALISED correlation of ref against x[L:L+len(ref)].

    ⚠ Energy normalisation is not optional. Raw FFT correlation is maximised by
    whatever region of x carries the most energy, so an unnormalised argmax
    lands on the loudest syllable rather than the matching one.
    """
    from scipy import signal as sg
    r = ref - ref.mean()
    y = x - x.mean()
    if len(y) < len(r) + 1:
        return 0
    c = sg.correlate(y, r, mode="valid", method="fft")
    e = np.sqrt(np.maximum(sg.correlate(y * y, np.ones(len(r)), mode="valid",
                                        method="fft"), 0.0))
    return int(np.argmax(c / np.maximum(e, 1e-9)))


def take(x, lag, want):
    """The `want` samples of x that line up with ref[0:want] at this lag."""
    if lag >= 0:
        seg = x[lag:lag + want]
    else:
        seg = np.concatenate([np.zeros(-lag), x[:want + lag]])
    if len(seg) < want:
        seg = np.concatenate([seg, np.zeros(want - len(seg))])
    return seg


def score_to(ref, y, span=4000):
    """Best NCC of y against ref allowing ONE global sub-sample shift.

    ⚠ Needed because the blind arm builds its average in the ANCHOR's time
    base, which sits an encoder-delay (plus any lead-in) away from the source.
    Scoring without this re-alignment compares two offset signals and returns
    ~0 no matter how good the average is. One global lag is also exactly what a
    VDB best-match search grants, so this is not extra freedom.
    """
    pad = np.concatenate([np.zeros(span), y, np.zeros(span)])
    lag = coarse_lag(ref, pad)
    ds = np.arange(-FRAC_SPAN, FRAC_SPAN + 1e-9, FRAC_STEP)
    best = -2.0
    for dl in (-1, 0, 1):
        seg = take(pad, lag + dl, len(ref))
        best = max(best, float(ncc_multi(ref, frac_shift_multi(seg, ds)).max()))
    return best


def align(ref, x, want):
    """-> (aligned segment of x, ncc, fractional offset). Sub-sample."""
    L = coarse_lag(ref[:want], x)
    ds = np.arange(-FRAC_SPAN, FRAC_SPAN + 1e-9, FRAC_STEP)
    best = (None, -2.0, 0.0)
    for dl in (-1, 0, 1):
        seg = take(x, L + dl, want)
        Y = frac_shift_multi(seg, ds)
        v = ncc_multi(ref[:want], Y)
        k = int(np.argmax(v))
        if v[k] > best[1]:
            best = (Y[k], float(v[k]), L + dl + float(ds[k]))
    return best


def run_group(job):
    """One (source, condition) cell: N encoded copies, both alignment arms."""
    tag, src_wav, filler_wavs, jitter, n_copies, seed, tmpdir = job
    rng = np.random.default_rng(seed)
    tmp = Path(tmpdir)
    s = load_wav(src_wav)
    if s is None:
        return None
    want = len(s)
    copies, pads = [], []
    for i in range(n_copies):
        fill = load_wav(filler_wavs[i % len(filler_wavs)])
        if fill is None:
            continue
        # ⚠ 1152 samples is one MPEG-2 Layer III granule pair at 16 kHz; the
        # jitter must exceed it or every copy lands on the same frame grid.
        pad = int(rng.integers(0, 1600)) if jitter else 0
        pads.append(pad)
        cont = np.concatenate([np.zeros(pad), s, fill])
        y = chain(cont, tmp, f"{tag}_{i}")
        if y is not None and len(y) > want:
            copies.append(y)
    if len(copies) < 8:
        return None
    return {"tag": tag, "src": s, "copies": copies, "pads": pads}


def measure(cell, ns):
    """-> per-N curves for the oracle and blind alignment arms."""
    s, copies, want = cell["src"], cell["copies"], len(cell["src"])
    aln = {"oracle": [], "blind": []}
    lags = {"oracle": [], "blind": []}
    for c in copies:
        seg, v, d = align(s, c, want)
        aln["oracle"].append((seg, v))
        lags["oracle"].append(d)
    # blind arm: anchor is the FIRST copy, cut with no knowledge of the source
    anchor = copies[0][:want + 2000]
    for c in copies:
        seg, v, d = align(anchor, c, want)
        aln["blind"].append((seg, v))
        lags["blind"].append(d)
    A = aln

    out = {}
    for arm in ("oracle", "blind"):
        segs = [nrm(x) for x, _v in A[arm]]
        segs = [x for x in segs if x is not None]
        curve = {}
        for n in ns:
            if n > len(segs):
                continue
            avg = np.mean(np.asarray(segs[:n]), axis=0)
            curve[n] = score_to(s, avg)
        out[arm] = {"curve": curve,
                    "single": float(np.median([v for _x, v in A[arm]])),
                    "lag_sd": float(np.std(lags[arm]))}
    # pairwise, at oracle alignment: are the artefacts independent at all?
    segs = [nrm(x) for x, _v in A["oracle"] if nrm(x) is not None]
    pw = [float(np.dot(segs[i], segs[j]))
          for i in range(min(8, len(segs)))
          for j in range(i + 1, min(8, len(segs)))]
    out["pairwise"] = float(np.median(pw)) if pw else None
    out["n_copies"] = len(copies)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--copies", type=int, default=32)
    ap.add_argument("--sources", type=int, default=6)
    a = ap.parse_args()
    ns = [n for n in (1, 2, 4, 8, 16, 32) if n <= a.copies]

    tmp = Path(tempfile.mkdtemp(prefix="avgrec_"))
    print(f"scratch {tmp}")
    srcs = SOURCES[:a.sources]
    print(f"rendering {len(srcs)} sources + {len(FILLERS)} fillers, "
          f"{NW} workers")

    def rend(it):
        kind, i, text = it
        p = og.render(text, tmp / f"{kind}{i}.wav")
        return kind, i, p

    jobs = ([("src", i, t) for i, t in enumerate(srcs)]
            + [("fil", i, t) for i, t in enumerate(FILLERS)])
    src_wav, fil_wav = {}, {}
    with cf.ThreadPoolExecutor(max_workers=NW) as ex:
        for kind, i, p in ex.map(rend, jobs):
            if p:
                (src_wav if kind == "src" else fil_wav)[i] = p
    print(f"  {len(src_wav)} sources, {len(fil_wav)} fillers")
    fillers = [fil_wav[i] for i in sorted(fil_wav)]
    if not src_wav or not fillers:
        print("render failed")
        return 1
    for i in sorted(src_wav):
        s = load_wav(src_wav[i])
        print(f"    src{i}  {len(s)/SR:.2f}s")

    cells = []
    for cond, jit in (("aligned", False), ("jittered", True)):
        for i in sorted(src_wav):
            cells.append((f"{cond}_{i}", src_wav[i], fillers, jit,
                          a.copies, 1000 + i, str(tmp)))
    print(f"\nencoding {len(cells)} cells x {a.copies} copies through "
          f"LAME 3.92, {NW} workers")
    with cf.ThreadPoolExecutor(max_workers=NW) as ex:
        got = [c for c in ex.map(run_group, cells) if c]
    print(f"  {len(got)} cells built")

    res = {}
    for cell in got:
        res[cell["tag"]] = measure(cell, ns)

    # ---- the null: average copies drawn from DIFFERENT sources -------------
    print("\nnull: averaging copies of DIFFERENT sources (procedure control)")
    bycond = {}
    for cell in got:
        bycond.setdefault(cell["tag"].rsplit("_", 1)[0], []).append(cell)
    nulls = {}
    for cond, cs in bycond.items():
        if len(cs) < 2:
            continue
        base = cs[0]
        want = len(base["src"])
        anchor = base["copies"][0][:want + 2000]
        segs = []
        for k in range(max(ns)):
            c = cs[k % len(cs)]
            src = c["copies"][k % len(c["copies"])]
            seg, _v, _d = align(anchor, src, want)
            n = nrm(seg)
            if n is not None:
                segs.append(n)
        curve = {}
        for n in ns:
            if n <= len(segs):
                curve[n] = score_to(base["src"],
                                    np.mean(np.asarray(segs[:n]), 0))
        nulls[cond] = curve

    print("\n" + "=" * 78)
    print("AVERAGING N ENCODED COPIES -> NCC AGAINST THE KNOWN SOURCE")
    hdr = "".join(f"{'N=' + str(n):>9s}" for n in ns)
    for cond in ("aligned", "jittered"):
        keys = sorted(k for k in res if k.startswith(cond))
        if not keys:
            continue
        print(f"\n  [{cond}]  " + ("source at sample 0, differing filler after"
                                   if cond == "aligned"
                                   else "random lead-in, frame grid differs"))
        print(f"  {'arm':<9s}{'pairwise':>10s}{hdr}{'gain':>9s}")
        print("  " + "-" * (19 + 9 * len(ns) + 9))
        for arm in ("oracle", "blind"):
            cur = {n: float(np.median([res[k][arm]["curve"][n] for k in keys
                                       if n in res[k][arm]["curve"]]))
                   for n in ns}
            pw = float(np.median([res[k]["pairwise"] for k in keys
                                  if res[k]["pairwise"] is not None]))
            g = cur[max(cur)] - cur[1] if 1 in cur else float("nan")
            print(f"  {arm:<9s}{pw:>10.4f}"
                  + "".join(f"{cur[n]:>9.4f}" for n in ns)
                  + f"{g:>+9.4f}")
        # ⚠ SANITY GATE. A single channel-matched copy must score ~0.94
        # against its own source -- that is the number office_gap.py reports
        # for `ours`. Anything far below it means the ALIGNMENT is broken and
        # nothing else in this table can be read.
        sng = float(np.median([res[k]["oracle"]["single"] for k in keys]))
        flag = "" if sng > 0.80 else "   <-- ALIGNMENT BROKEN, table is void"
        print(f"  {'(single)':<9s}{'':>10s}{sng:>9.4f}"
              f"{'':>{9 * (len(ns) - 1)}s}{'':>9s}{flag}")
        if cond in nulls:
            c = nulls[cond]
            print(f"  {'NULL':<9s}{'':>10s}"
                  + "".join(f"{c.get(n, float('nan')):>9.4f}" for n in ns)
                  + f"{c[max(c)] - c[1]:>+9.4f}"
                  + "   <- different sources")

    print("\n" + "=" * 78)
    print("PRE-REGISTERED READ")
    ok = True
    for cond in ("aligned", "jittered"):
        keys = sorted(k for k in res if k.startswith(cond))
        if not keys:
            continue
        cur = {n: float(np.median([res[k]["blind"]["curve"][n] for k in keys
                                   if n in res[k]["blind"]["curve"]]))
               for n in ns}
        nmax = max(cur)
        gain = cur[nmax] - cur[1]
        mono = all(cur[ns[i + 1]] >= cur[ns[i]] - 0.002
                   for i in range(len(ns) - 1) if ns[i + 1] in cur)
        verdict = ("PASS" if gain >= 0.02 and mono else
                   "FAIL" if gain < 0.005 else "MARGINAL")
        ok = ok and verdict == "PASS"
        print(f"  {cond:<9s} blind gain N=1 -> N={nmax}: {gain:+.4f}   "
              f"monotone {mono}   >>> {verdict}")
    print("\n  pairwise ~1.0  => artefacts are CORRELATED, nothing to average"
          "\n  pairwise low   => artefacts independent, 1/sqrt(N) applies")
    print("  blind ~= oracle => alignment works without the source, which is"
          "\n                    the only case real S4 audio allows")

    p = DATA / "avg_recover_test.json"
    p.write_text(json.dumps(
        {"ns": ns,
         "cells": {k: {arm: v[arm] for arm in ("oracle", "blind")}
                   | {"pairwise": v["pairwise"], "n_copies": v["n_copies"]}
                   for k, v in res.items()},
         "nulls": {k: {str(n): x for n, x in v.items()}
                   for k, v in nulls.items()}},
        indent=1), encoding="utf-8")
    print(f"\nwrote {p}")
    return 0 if ok else 0


if __name__ == "__main__":
    sys.exit(main())
