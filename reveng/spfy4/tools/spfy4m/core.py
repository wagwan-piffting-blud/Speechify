"""Measurement primitives for the Speechify-4 comparison work.

WHY THIS EXISTS
---------------
The engine is verified by a differential audit (226/226, run after every
build). The instruments that JUDGE the engine had no tests at all, and every
significant error in this project has come from that layer, not the engine:

  * a contour metric read against a broken transcript -> a retracted headline
  * a tagged-output parser silently dropping tokens -> an FE bug reported
    that did not exist
  * isolated renders summed with their padding -> a REVERSED conclusion about
    articulation versus pauses
  * a regex lookbehind bug that let a test variant "win" on garbage
  * levers that were simply disconnected (MISSING_JOIN_COST, three
    SPFY_FE_HOST_*, SPFY_DP_F0_SCOPE=2)

So: ONE implementation of each measurement, and nothing lands here until
`selftest.py` proves it recovers a synthetic case whose answer is known.

CONTRACT FOR EVERY FUNCTION HERE
--------------------------------
1. It states its known confounds in its docstring.
2. It has a synthetic ground-truth test in selftest.py.
3. Where a confound is unavoidable, the API makes the wrong call hard --
   e.g. rate fitting takes ONSETS, never file durations, because file
   durations carry per-render FE padding.
"""
import json
import random
import re
import subprocess
import os
import wave
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy import signal as _sig

SR = 8000
FRAME, HOP = 0.020, 0.005
VAD_DB = -34.0          # project-established VAD level, relative to peak
MIN_PAUSE = 0.040


# ---------------------------------------------------------------- audio ----
def load_audio(path, sr=SR):
    """Mono float64 at `sr`. Resamples with a rational filter, not FFT crop."""
    x, s = sf.read(str(path), dtype="float64")
    if x.ndim > 1:
        x = x.mean(1)
    if s != sr:
        g = np.gcd(int(s), int(sr))
        x = _sig.resample_poly(x, sr // g, s // g)
    return x, sr


def rms_envelope(x, sr, frame=FRAME, hop=HOP):
    """(envelope, hop_seconds). Confound: frame length sets the shortest
    resolvable gap -- do not ask for pauses below ~1 frame."""
    n, h = int(frame * sr), int(hop * sr)
    if len(x) < n:
        return np.zeros(1), h / sr
    m = 1 + (len(x) - n) // h
    idx = np.arange(n)[None, :] + h * np.arange(m)[:, None]
    return np.sqrt(np.mean(x[idx] ** 2, axis=1) + 1e-12), h / sr


def silences(x, sr, min_dur=MIN_PAUSE, vad_db=VAD_DB, floor_guard_db=6.0):
    """[(t0, t1)] of low-energy runs.

    CONFOUND (measured): the detector is channel-sensitive. Adding noise
    RAISES the 5th-percentile floor, which raises the threshold, which finds
    MORE silence -- +40% total at 25 dB SNR. So when comparing two recordings
    of different cleanliness, always report both noise floors and check which
    way the bias runs. Use `noise_floor_db`.
    """
    e, hop = rms_envelope(x, sr)
    db = 20 * np.log10(e / (e.max() + 1e-12) + 1e-12)
    thr = max(vad_db, float(np.percentile(db, 5)) + floor_guard_db)
    quiet = db < thr
    out, i = [], 0
    while i < len(quiet):
        if not quiet[i]:
            i += 1
            continue
        j = i
        while j < len(quiet) and quiet[j]:
            j += 1
        if (j - i) * hop >= min_dur:
            out.append((i * hop, j * hop))
        i = j
    return out


def noise_floor_db(x, sr):
    """5th-percentile frame energy relative to peak. Report this whenever two
    recordings are compared -- see the confound on `silences`."""
    e, _h = rms_envelope(x, sr)
    return float(20 * np.log10(np.percentile(e, 5) / (e.max() + 1e-12) + 1e-12))


# ------------------------------------------------------------------ f0 ----
def f0_track(x, sr, fmin=60.0, fmax=340.0):
    """(f0, t) via harvest+stonemask. 0 = unvoiced."""
    import pyworld as pw
    f0, t = pw.harvest(x, sr, f0_floor=fmin, f0_ceil=fmax, frame_period=5.0)
    return pw.stonemask(x, f0, t, sr), t


def clean_octaves(f0, rms=None):
    """Fold 2x / 0.5x tracking errors toward the median.

    CONFOUND: real octave jumps in speech are indistinguishable from tracker
    errors by this rule. It is safe for comparing CONTOURS, not for claiming
    a speaker's true range. Measured impact: apparent 194-219 Hz "peaks" in
    our renders were tracker doubling, not audio.
    """
    out = np.asarray(f0, dtype=float).copy()
    v = out > 0
    if v.sum() < 3:
        return out
    med = float(np.median(out[v]))
    for i in np.flatnonzero(v):
        while out[i] > 1.7 * med:
            out[i] /= 2.0
        while out[i] < 0.58 * med:
            out[i] *= 2.0
    if rms is not None and len(rms) == len(out):
        out[(out > 0) & (rms < 0.04 * (rms.max() or 1.0))] = 0.0
    return out


def contour_norm(f0, t, t0, t1, n=24):
    """Median F0 in `n` equal steps of NORMALISED time between t0 and t1.

    Normalised time is mandatory when comparing conditions of different
    length: accent AUC and any frame-counting metric are duration-confounded,
    and time-stretching alone can move them with zero prosodic change.
    """
    step = (t1 - t0) / n
    out = []
    for k in range(n):
        m = (t >= t0 + k * step) & (t < t0 + (k + 1) * step) & (f0 > 0)
        out.append(float(np.median(f0[m])) if m.sum() >= 2 else np.nan)
    return np.array(out)


def prominence_st(f0, t, spans, i, ctx_words=5):
    """Semitones from a LOCAL BASELINE to word `i`'s F0 peak.

    ⚠ The baseline window is measured in WORDS, not seconds, and that is the
    whole point. The previous implementation used a fixed +/-1.5 s window,
    which made the metric DURATION-CONFOUNDED: time-stretching an utterance
    changed how much context fell inside the window, so accent separation
    moved even though `SPFY_RATE` leaves unit selection bit-identical and the
    pitch content is literally the same audio. That confound silently flipped
    the DP F0 verdict between two runs of the same code.

    `spans` is [(start, end)] per word; returns None when there is too little
    voiced material to measure.
    """
    if not 0 <= i < len(spans):
        return None
    a, b = spans[i]
    m = (t >= a) & (t < b) & (f0 > 0)
    if m.sum() < 3:
        return None
    lo = max(0, i - ctx_words)
    hi = min(len(spans) - 1, i + ctx_words)
    bm = (t >= spans[lo][0]) & (t < spans[hi][1]) & (f0 > 0)
    if bm.sum() < 10:
        return None
    # ⚠ FRAME-COUNT INVARIANCE. A percentile over MORE samples estimates the
    # true peak better, so a time-stretched render (more frames per word for
    # identical pitch content) reports HIGHER prominence with no prosodic
    # change. Measured: SPFY_RATE=0.91 moved accent separation 1.775 -> 2.475
    # st on doppler_radar while unit selection stayed bit-identical. Both
    # series are therefore resampled onto a FIXED grid before any order
    # statistic is taken.
    pk = float(np.percentile(_fixed_grid(f0, t, a, b), 90))
    base = float(np.median(_fixed_grid(f0, t, spans[lo][0], spans[hi][1],
                                       n=128)))
    if pk <= 0 or base <= 0:
        return None
    return 12.0 * np.log2(pk / base)


def _fixed_grid(f0, t, t0, t1, n=32):
    """Voiced F0 resampled onto `n` points spanning [t0, t1).

    Order statistics (percentile, median) are sample-count biased, so every
    window must be reduced to the same number of points before one is taken.
    """
    m = (f0 > 0) & (t >= t0) & (t < t1)
    if m.sum() == 0:
        return np.array([0.0])
    if m.sum() == 1:
        return np.repeat(f0[m], n)
    return np.interp(np.linspace(t0, t1, n), t[m], f0[m])


def accent_separation(f0, t, spans, accented, ctx_words=5):
    """Mean prominence of accented words minus unaccented. nan if either
    class is empty. Duration-invariant via `prominence_st`."""
    pos, neg = [], []
    for i in range(min(len(spans), len(accented))):
        p = prominence_st(f0, t, spans, i, ctx_words)
        if p is not None:
            (pos if accented[i] else neg).append(p)
    if not pos or not neg:
        return float("nan")
    return float(np.mean(pos) - np.mean(neg))


def shape_distance(ours, theirs):
    """RMS semitone distance after removing each contour's own mean.

    Mean removal is deliberate: absolute pitch level is a separate lever, and
    leaving it in lets a level match disguise a shape mismatch. Returns nan
    if fewer than 8 steps are jointly voiced.
    """
    ours, theirs = np.asarray(ours, float), np.asarray(theirs, float)
    m = ~np.isnan(ours) & ~np.isnan(theirs) & (ours > 0) & (theirs > 0)
    if m.sum() < 8:
        return float("nan")
    a = 12.0 * np.log2(ours[m])
    b = 12.0 * np.log2(theirs[m])
    return float(np.sqrt(np.mean(((a - a.mean()) - (b - b.mean())) ** 2)))


# --------------------------------------------------------------- timing ----
def span_from_onsets(onsets, i0, i1):
    """First-onset to last-onset. THE padding-safe span measure.

    Never use file duration for this. Every render carries FE lead-in and
    lead-out padding; summing it over 13-23 sentences biased a rate fit hard
    enough to reverse the articulation-versus-pause conclusion.
    """
    if i1 <= i0 or i1 >= len(onsets):
        return float("nan")
    return onsets[i1] - onsets[i0]


def fit_rate(ours, theirs, min_span=1.0):
    """Robust scale k with theirs ~= k * ours, from paired SPANS.

    Median of ratios, not least squares: a single mis-segmented sentence
    would otherwise drag the fit. Spans shorter than `min_span` are dropped --
    onset jitter dominates them (measured noise floor ~0.12 s on 2-5 word
    sentences, from verbatim-repeated sentences in the corpus).
    """
    r = [b / a for a, b in zip(ours, theirs)
         if a > 0.2 and b > min_span]
    return float(np.median(r)) if r else float("nan")


def repeat_noise_floor(texts, spans):
    """Empirical noise floor from spans of VERBATIM-REPEATED text.

    The corpus repeats whole sentences ("Flooding ongoing." twice), so the
    spread across identical text is pure instrument noise and costs nothing
    to collect. Any flag threshold must clear this. Returns (n_groups, std).
    """
    from collections import defaultdict
    g = defaultdict(list)
    for tx, s in zip(texts, spans):
        g[tx.strip().lower()].append(s)
    d = [abs(v[i] - v[j]) for v in g.values() if len(v) > 1
         for i in range(len(v)) for j in range(i + 1, len(v))]
    return (len([v for v in g.values() if len(v) > 1]),
            float(np.max(d)) if d else 0.0)


# --------------------------------------------------------------- render ----
def render(text, exe, vin, vdb, vcf, env_extra=None, out=None):
    """Canonical render. Returns (x, sr, onsets, stdout, sha).

    Always strips inherited SPFY_* so a stale variable from the caller's
    shell cannot silently change the result -- that has happened.
    """
    import hashlib
    out = Path(out or r"/home/wags/ctmp/_spfy4m.wav")
    wev = out.with_suffix(".wev")
    env = os.environ.copy()
    for k in [k for k in env if k.startswith("SPFY_")]:
        env.pop(k, None)
    env["SPFY_WORD_EVENTS_FILE"] = str(wev)
    env.update(env_extra or {})
    r = subprocess.run([str(exe), str(vin), str(vdb), str(vcf), text,
                        str(out)], capture_output=True, text=True, env=env,
                       check=False)
    x, sr = load_audio(out)
    ons = [int(l.split()[0]) / SR for l in wev.read_text().splitlines()
           if l.split()] if wev.exists() else []
    sha = hashlib.sha1(out.read_bytes()).hexdigest()[:10]
    return x, sr, ons, r.stdout + r.stderr, sha


def wav_duration(path):
    with wave.open(str(path)) as w:
        return w.getnframes() / w.getframerate()


# ------------------------------------------------- phoneme-dump alignment --
_PHN_WORD = re.compile(
    r"#\s*word\s+(\d+)\s+text_off=(\d+)\s+text_len=(\d+)")


def phn_words(path, text=None):
    """Word boundaries from a `dumpwav --phonemes` dump.

    [(sample_offset, text_off, text_len)] — or, when `text` is supplied,
    [(word, sample_offset)] with the word sliced straight out of the input
    string.

    WHY THIS IS THE RIGHT INSTRUMENT: this is word-alignment GROUND TRUTH
    with no ASR anywhere ([[reference_word_idx_misaligned]]). Whisper has
    invalidated project measurements four or five times; the phoneme dump
    cannot, because it is the engine's own account of what it emitted.

    ⚠ Compare per-word INTERVALS, not cumulative offsets. Cumulative drift
    grows under BOTH a wrong word index and an honest duration difference, so
    it cannot separate them. Intervals can: an index bug puts a neighbour's
    material inside a word's span and the error does NOT cancel, whereas a
    duration difference lands on pause-bearing gaps and partially recovers.

    Was triplicated across three throwaway scripts before it landed here.
    """
    out = []
    for line in Path(path).read_text(encoding="utf-8",
                                     errors="replace").splitlines():
        m = _PHN_WORD.match(line)
        if m:
            out.append((int(m.group(1)), int(m.group(2)), int(m.group(3))))
    if text is None:
        return out
    return [(text[off:off + ln], smp) for smp, off, ln in out]


# --------------------------------------------------------- audio format ----
def audio_format(path):
    """Container/codec facts via ffprobe: codec, sr, ch, kbps, secs.

    Merged here because the ENCODING turned out to be load-bearing, not
    cosmetic. Two findings rest on it:

      * The Wayback CRS haul is 16 kHz mono 24 kbps MP3, and that signature
        separates real CRS output from human PSAs and briefings with zero
        false positives -- better than any acoustic feature tried
        ([[reference_wayback_crs_harvest]]).
      * A reference sounding "duller" than another was entirely 16 kHz/24 kbps
        vs 44.1 kHz/129 kbps, NOT an engine difference. Without checking
        format that would have been read as evidence about the synthesiser.

    Returns {} when ffprobe cannot read the file -- callers must treat an
    empty dict as unknown rather than as zeros.
    """
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "quiet", "-print_format", "json",
             "-show_streams", "-show_format", str(path)],
            capture_output=True, text=True, timeout=60, check=False).stdout
        d = json.loads(out)
    except Exception:                                       # noqa: BLE001
        return {}
    s = next((x for x in d.get("streams", [])
              if x.get("codec_type") == "audio"), {})
    f = d.get("format", {})
    # ⚠ ffprobe prints a VALID EMPTY JSON OBJECT for a missing or non-media
    # file and signals the failure only through its exit code. Parsing
    # succeeds, so without this guard the caller gets sr=0/ch=0 zeros that
    # look like measurements. Caught by the selftest, not by inspection.
    if not s:
        return {}

    def _num(v, cast, default=0):
        try:
            return cast(v)
        except (TypeError, ValueError):
            return default

    return {"codec": s.get("codec_name"),
            "sr": _num(s.get("sample_rate"), int),
            "ch": _num(s.get("channels"), int),
            "kbps": round(_num(f.get("bit_rate"), int) / 1000),
            "secs": _num(f.get("duration"), float, 0.0)}


# ------------------------------------------------------ pairing controls ---
def pearson(xs, ys):
    """Pearson r, or None when it is undefined (n<3 or zero variance)."""
    if len(xs) != len(ys) or len(xs) < 3:
        return None
    n = float(len(xs))
    mx, my = sum(xs) / n, sum(ys) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    den = (sum((x - mx) ** 2 for x in xs)
           * sum((y - my) ** 2 for y in ys)) ** 0.5
    return num / den if den else None


def permutation_null(xs, ys, n_perm=2000, seed=0):
    """Is a correlation better than RANDOM pairing of the same two sets?

    ⚠ THE REASON THIS EXISTS. A correlation quoted on its own is not
    evidence: the pooled unit-agreement metric in this project scored the
    same on UNRELATED text as on related text, and only a null revealed it
    ([[reference_pool_membership_is_prsl]]). Shuffling one side destroys the
    true pairing while preserving both distributions exactly, so anything
    left is structure the pairing did not supply.

    Returns {"real", "p", "null_hi", "n"} where `p` is the two-sided
    fraction of shuffles reaching |r| at least as large as the real one.
    A LOW p means the pairing carries information.

    Use on groups of >=12; a null over n=4 is noise dressed as a statistic.
    """
    real = pearson(xs, ys)
    if real is None:
        return {"real": None, "p": None, "null_hi": None, "n": len(xs)}
    rng = random.Random(seed)
    sh, null = list(ys), []
    for _ in range(n_perm):
        rng.shuffle(sh)
        v = pearson(xs, sh)
        if v is not None:
            null.append(v)
    if not null:
        return {"real": real, "p": None, "null_hi": None, "n": len(xs)}
    null.sort()
    return {"real": real,
            "p": sum(1 for v in null if abs(v) >= abs(real)) / len(null),
            "null_hi": null[max(int(0.975 * len(null)) - 1, 0)],
            "n": len(xs)}


def dtw_path(a, b, band=200):
    """Banded DTW alignment path between two frame sequences.

    -> (ia, ib), equal-length index arrays walking a[0]..a[n-1] against
    b[0]..b[m-1]. `a` and `b` are (frames, dims); CMVN them first if the two
    recordings went through different channels.

    STEP PATTERN. (i-1,j-1), (i-1,j-2), (i-2,j-1) — Itakura-style, chosen
    because it has NO same-row dependency, so each row is one vectorised
    numpy operation instead of a Python loop over columns. At 5400 frames a
    side that is the difference between seconds and minutes.

    ⚠ CONFOUND 1 — SLOPE IS CONSTRAINED TO [1/2, 2]. That is the price of the
    step pattern. Far wider than anything in this project (S4/S3 duration runs
    ~1.10) but it will silently CLIP rather than fail if handed something with
    a genuine 2x local stretch.

    ⚠ CONFOUND 2 — THE BAND IS A PRIOR. Columns are searched only within
    `band` frames of the diagonal j = i*(m-1)/(n-1). A pause difference larger
    than the band cannot be crossed, and the path will ride the band edge
    instead of failing loudly. Check `dtw_slope` for a path pinned at the
    limit before trusting a map.

    ⚠ CONFOUND 3 — THIS IS NOT A NEUTRAL REFEREE. Where two renders chose the
    SAME units, the frames match better and the path is more confident. Do not
    use a DTW map to locate probes and then treat the resulting agreement as
    independent of it; price the whole pipeline with a control that uses the
    same map on audio of known provenance.
    """
    a = np.asarray(a, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64)
    n, m = len(a), len(b)
    if n < 3 or m < 3:
        return np.arange(n), np.clip(np.arange(n), 0, m - 1)
    band = int(max(2, min(band, m)))
    w = 2 * band + 1
    ratio = (m - 1) / max(n - 1, 1)
    lo = np.clip(np.rint(np.arange(n) * ratio).astype(np.int64) - band,
                 -band, m - 1)
    cols = lo[:, None] + np.arange(w)[None, :]
    valid = (cols >= 0) & (cols < m)
    safe = np.clip(cols, 0, m - 1)

    # Frame distances, band-shaped. Built in row BLOCKS: the natural
    # expression allocates an (n, w, dims) intermediate, which at a 5 ms hop
    # over a 54 s utterance is 830 MB and simply dies.
    d = np.empty((n, w), dtype=np.float64)
    step = max(1, int(4e6 // max(w * a.shape[1], 1)))
    for i0 in range(0, n, step):
        i1 = min(n, i0 + step)
        blk = a[i0:i1, None, :] - b[safe[i0:i1]]
        d[i0:i1] = np.sqrt(np.maximum((blk * blk).sum(-1), 0.0))
    d[~valid] = np.inf

    INF = np.inf
    acc = np.full((n, w), INF)
    ptr = np.zeros((n, w), dtype=np.int8)
    start = -lo[0]                                  # column holding j == 0
    if 0 <= start < w:
        acc[0, start] = d[0, start]

    def shifted(row, s):
        """`row` re-indexed so column k means the same j it did `s` back."""
        out = np.full(w, INF)
        k = np.arange(w) + s
        ok = (k >= 0) & (k < w)
        out[ok] = row[k[ok]]
        return out

    for i in range(1, n):
        s1 = lo[i] - lo[i - 1]
        cand = [shifted(acc[i - 1], s1 - 1), shifted(acc[i - 1], s1 - 2)]
        if i >= 2:
            cand.append(shifted(acc[i - 2], lo[i] - lo[i - 2] - 1))
        else:
            cand.append(np.full(w, INF))
        stack = np.vstack(cand)
        best = np.argmin(stack, axis=0)
        acc[i] = stack[best, np.arange(w)] + d[i]
        ptr[i] = best.astype(np.int8)

    end = m - 1 - lo[n - 1]
    if not (0 <= end < w) or not np.isfinite(acc[n - 1, end]):
        fin = np.where(np.isfinite(acc[n - 1]))[0]
        if len(fin) == 0:
            return np.arange(n), np.clip(
                np.rint(np.arange(n) * ratio).astype(np.int64), 0, m - 1)
        end = int(fin[np.argmin(acc[n - 1, fin])])

    ia, ib, i, k = [], [], n - 1, int(end)
    while i >= 0:
        j = lo[i] + k
        ia.append(i)
        ib.append(int(np.clip(j, 0, m - 1)))
        if i == 0:
            break
        p = ptr[i, k]
        if p == 2 and i >= 2:
            k = lo[i] + k - 1 - lo[i - 2]
            i -= 2
        else:
            k = lo[i] + k - (1 if p == 0 else 2) - lo[i - 1]
            i -= 1
        k = int(np.clip(k, 0, w - 1))
    return np.asarray(ia[::-1]), np.asarray(ib[::-1])


def dtw_map(a, b, band=200):
    """DTW as a dense monotone lookup: index in `a` -> index in `b`.

    -> an int array of length len(a). Where the path visits one `a` frame
    several times the MEDIAN target is taken, so a plateau maps to its middle
    rather than to whichever end the backtrack happened to reach first.
    """
    ia, ib = dtw_path(a, b, band)
    out = np.full(len(a), -1, dtype=np.int64)
    i = 0
    while i < len(ia):
        j = i
        while j + 1 < len(ia) and ia[j + 1] == ia[i]:
            j += 1
        out[ia[i]] = int(np.median(ib[i:j + 1]))
        i = j + 1
    # `a` frames the path skipped (a 2-step) get filled by interpolation.
    known = np.where(out >= 0)[0]
    if len(known) < 2:
        return np.clip(np.arange(len(a)), 0, len(b) - 1)
    out = np.rint(np.interp(np.arange(len(a)), known,
                            out[known])).astype(np.int64)
    return np.clip(np.maximum.accumulate(out), 0, len(b) - 1)


def dtw_slope(mapping, win=50):
    """Local slope d(target)/d(source) of a `dtw_map`, same length.

    The diagnostic that tells a TIME-SCALED difference from a PAUSE
    difference: a slope near 1.0 through speech with spikes at gaps means the
    two renders run at the same rate and differ in silence, which is a
    different mechanism from one being uniformly slower.
    """
    mapping = np.asarray(mapping, dtype=np.float64)
    n = len(mapping)
    if n < 2 * win + 2:
        win = max(1, n // 4)
    i = np.arange(n)
    a = np.clip(i - win, 0, n - 1)
    b = np.clip(i + win, 0, n - 1)
    return (mapping[b] - mapping[a]) / np.maximum(b - a, 1)


def matched_rate_null(hits, n_perm=5000, seed=0):
    """Permutation null for a HIT RATE rather than a correlation.

    `permutation_null` above only handles a correlation between two vectors.
    Identification tasks produce a rate instead -- "how often did model i
    explain observation i?" -- and comparing that to ANALYTIC chance (1/N) is
    the weaker control, because it assumes the alternatives are
    interchangeable. In unit selection they are not: a slot's rivals were
    PRESELECTED to be acoustically similar, and analytic chance is also blind
    to a bias where some model wins against any observation at all.

    `hits` is an n x n array: hits[i][j] is 1.0 if model i explains
    observation j, 0.0 if not, NaN where the comparison is undefined. The
    diagonal is the real pairing; a shuffle reads off hits[i][perm[i]], which
    destroys the pairing while preserving every marginal exactly.

    -> {"real", "null_mean", "null_hi" (99th pct), "p", "n", "n_perm"}
    A LOW p means the pairing, not a per-model bias, produced the rate.
    """
    h = np.asarray(hits, dtype=float)
    if h.ndim != 2 or h.shape[0] != h.shape[1] or h.shape[0] < 2:
        return {"real": None, "null_mean": None, "null_hi": None,
                "p": None, "n": 0, "n_perm": 0}
    n = h.shape[0]
    diag = np.diag(h)
    ok = ~np.isnan(diag)
    real = float(np.mean(diag[ok])) if ok.any() else 0.0
    rng = np.random.default_rng(seed)
    idx = np.arange(n)
    null = np.empty(n_perm)
    for t in range(n_perm):
        v = h[idx, rng.permutation(idx)]
        m = ~np.isnan(v)
        null[t] = float(np.mean(v[m])) if m.any() else 0.0
    return {"real": real, "null_mean": float(null.mean()),
            "null_hi": float(np.percentile(null, 99)),
            "p": float(np.mean(null >= real)), "n": int(ok.sum()),
            "n_perm": n_perm}
