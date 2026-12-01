"""Synthetic ground-truth tests for the measurement primitives.

THE RULE: an instrument that cannot recover a transformation WE applied
ourselves cannot be trusted to measure S4. Every test here builds a signal
whose answer is known by construction, then demands the tool return it.

Each of these corresponds to a real bug that reached a conclusion:

  test_silence_recovery      pauses inserted at known times and durations
                             -> would have caught the pause-map thresholds
  test_rate_recovery         onsets scaled by a known k
                             -> would have caught the padding bias that
                                REVERSED the articulation/pause conclusion
  test_padding_bias_is_real  proves file duration is NOT a safe span, so the
                             API's refusal to use it is justified, not taste
  test_f0_recovery           a synthetic glide with a known contour
  test_octave_cleaner        known 2x errors injected into a clean track
  test_shape_distance        identity, level-invariance, known perturbation
  test_repeat_noise_floor    recovers a known spread from repeated items
  test_contour_norm          duration-invariance: the SAME contour sampled
                             over two different durations must score ~0

    python selftest.py
"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from spfy4m import core

SR = 8000
_results = []


def check(name, ok, detail):
    _results.append((name, ok, detail))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    return ok


def _speech_like(dur, sr=SR, f0=110.0, seed=0):
    """Voiced-ish signal: a pulse train with formant-ish shaping. Good enough
    for energy-based tests and trackable by harvest."""
    rng = np.random.default_rng(seed)
    n = int(dur * sr)
    t = np.arange(n) / sr
    x = np.zeros(n)
    period = int(sr / f0)
    if period > 0:
        x[::period] = 1.0
    b, a = [1.0], [1.0, -1.6, 0.85]
    from scipy.signal import lfilter
    x = lfilter(b, a, x)
    x += 0.001 * rng.standard_normal(n)
    return 0.5 * x / (np.max(np.abs(x)) + 1e-12), t


# ------------------------------------------------------------------------
def test_silence_recovery():
    """Known speech/silence layout must be recovered to within a frame."""
    gaps = [0.30, 0.12, 0.45, 0.20]
    chunks, truth, cursor = [], [], 0.0
    for i, g in enumerate(gaps):
        s, _ = _speech_like(0.60, seed=i)
        chunks.append(s)
        cursor += 0.60
        truth.append((cursor, cursor + g))
        chunks.append(np.zeros(int(g * SR)))
        cursor += g
    s, _ = _speech_like(0.60, seed=99)
    chunks.append(s)
    x = np.concatenate(chunks)

    got = core.silences(x, SR)
    # Match each true gap to the nearest detected one.
    errs, found = [], 0
    for t0, t1 in truth:
        cand = [(abs(a - t0) + abs(b - t1), a, b) for a, b in got]
        if not cand:
            continue
        d, a, b = min(cand)
        if abs(a - t0) < 0.05:
            found += 1
            errs.append(abs((b - a) - (t1 - t0)))
    ok = found == len(truth) and (max(errs) if errs else 9) < 0.035
    return check("silence_recovery", ok,
                 f"found {found}/{len(truth)} gaps, "
                 f"max duration error {max(errs)*1000 if errs else -1:.0f}ms "
                 f"(tol 35ms = 1.75 frames)")


def test_rate_recovery():
    """Onsets scaled by a known k: fit_rate must return k."""
    rng = np.random.default_rng(3)
    base = np.cumsum(rng.uniform(0.25, 0.60, 40))
    worst = 0.0
    for k in (0.85, 0.91, 1.00, 1.10, 1.25):
        ours = [base[i + 6] - base[i] for i in range(0, 30, 6)]
        theirs = [s * k for s in ours]
        got = core.fit_rate(ours, theirs)
        worst = max(worst, abs(got - k))
    return check("rate_recovery", worst < 1e-9,
                 f"max |k_fit - k_true| = {worst:.2e} over 5 rates")


def test_padding_bias_is_real():
    """Summing per-item durations that each carry padding must MIS-fit the
    rate, while onset spans recover it. This is the bug that reversed a
    conclusion; the test pins the API decision in place."""
    rng = np.random.default_rng(5)
    k_true, pad = 1.10, 0.22        # 220 ms of lead-in/out per render
    speech = rng.uniform(1.0, 4.0, 20)
    ours_span = speech
    theirs_span = speech * k_true
    ours_padded = speech + pad      # what "file duration" would give us

    k_good = core.fit_rate(ours_span, theirs_span)
    k_bad = core.fit_rate(ours_padded, theirs_span)
    ok = abs(k_good - k_true) < 1e-9 and abs(k_bad - k_true) > 0.05
    return check("padding_bias_is_real", ok,
                 f"onset spans -> k={k_good:.4f} (true {k_true}); "
                 f"padded durations -> k={k_bad:.4f}, "
                 f"error {100*(k_bad-k_true)/k_true:+.1f}%")


def test_f0_recovery():
    """A synthetic glide with a known F0 must be tracked within 50 cents."""
    sr, dur = SR, 2.0
    n = int(dur * sr)
    f_true = np.linspace(100.0, 150.0, n)
    phase = np.cumsum(2 * np.pi * f_true / sr)
    x = 0.5 * _sig_saw(phase)
    f0, t = core.f0_track(x, sr)
    v = f0 > 0
    if v.sum() < 10:
        return check("f0_recovery", False, "tracker found no voiced frames")
    idx = np.clip((t[v] * sr).astype(int), 0, n - 1)
    cents = 1200 * np.log2(f0[v] / f_true[idx])
    med = float(np.median(np.abs(cents)))
    return check("f0_recovery", med < 50.0,
                 f"median |error| = {med:.1f} cents over {v.sum()} frames "
                 f"(tol 50)")


def _sig_saw(phase):
    return 2.0 * (phase / (2 * np.pi) % 1.0) - 1.0


def test_octave_cleaner():
    """Known doubling/halving injected into a clean track must be undone."""
    rng = np.random.default_rng(7)
    clean = 110 + 8 * rng.standard_normal(400)
    dirty = clean.copy()
    dirty[50:70] *= 2.0
    dirty[200:215] *= 0.5
    fixed = core.clean_octaves(dirty)
    err_before = float(np.max(np.abs(dirty - clean)))
    err_after = float(np.max(np.abs(fixed - clean)))
    return check("octave_cleaner", err_after < 1.0 and err_before > 40.0,
                 f"max error {err_before:.1f} Hz -> {err_after:.3f} Hz")


def test_shape_distance():
    """Identity 0; level-shift invariant; known perturbation recovered."""
    rng = np.random.default_rng(11)
    a = 120 + 15 * rng.standard_normal(24)
    d_id = core.shape_distance(a, a)
    d_lvl = core.shape_distance(a * 2.0, a)          # +12 st, shape identical
    st = 1.5
    b = a.copy()
    b[::2] *= 2 ** (st / 12.0)                        # alternate steps up
    d_known = core.shape_distance(b, a)
    expect = st / 2.0                                  # half the steps moved
    ok = (abs(d_id) < 1e-9 and abs(d_lvl) < 1e-9
          and abs(d_known - expect) < 0.05)
    return check("shape_distance", ok,
                 f"identity {d_id:.2e}, level-shift {d_lvl:.2e}, "
                 f"known {st} st on half the steps -> {d_known:.3f} "
                 f"(expect {expect:.3f})")


def test_contour_norm_duration_invariance():
    """The SAME underlying contour sampled over two different durations must
    score ~0. This is what makes cross-condition comparison legal."""
    n = 4000
    t_fast = np.linspace(0, 2.0, n)
    t_slow = np.linspace(0, 3.0, n)
    shape = 120 + 20 * np.sin(np.linspace(0, np.pi, n))
    c_fast = core.contour_norm(shape, t_fast, 0, 2.0)
    c_slow = core.contour_norm(shape, t_slow, 0, 3.0)
    d = core.shape_distance(c_fast, c_slow)
    return check("contour_norm_duration_invariance", d < 0.02,
                 f"same shape at 2.0s vs 3.0s -> distance {d:.4f} st "
                 f"(tol 0.02)")


def test_accent_separation_duration_invariance():
    """Time-stretching must NOT change accent separation.

    `SPFY_RATE` leaves unit selection bit-identical, so a stretched render is
    the same pitch content on a longer clock. Any change in the metric is the
    metric's fault. The old fixed +/-1.5 s baseline window failed this, and
    that confound silently flipped the DP F0 verdict between two runs of
    identical code (doppler 0.660->0.150 with RATE on, 0.094->0.447 with it
    off).

    WARNING: the first version of this test only rescaled the time AXIS,
    keeping the frame count fixed -- so it PASSED against a metric that was
    still broken. A real stretch changes FRAMES PER WORD (1234 -> 1357 on
    doppler_radar), and an order statistic over more samples estimates a peak
    better. So each word needs F0 that VARIES within it, and the stretched
    track must be genuinely resampled, or the bug hides.
    """
    n_words, dur, hop = 24, 0.30, 0.005
    accented = [(i % 3 == 0) for i in range(n_words)]

    def build(rate):
        """Same pitch content, played at `rate` -> different frame count."""
        total = n_words * dur / rate
        t = np.arange(0, total, hop)
        f0 = np.zeros(t.shape)
        spans = []
        for i in range(n_words):
            a, b = i * dur / rate, (i + 1) * dur / rate
            spans.append((a, b))
            m = (t >= a) & (t < b)
            if not m.any():
                continue
            # A PEAK inside each word, so a percentile is sample-count
            # sensitive -- a flat word would hide the bug.
            u = (t[m] - a) / max(b - a, 1e-9)
            top = 3.0 if accented[i] else 0.25
            f0[m] = 110.0 * 2 ** ((top * np.sin(np.pi * u)) / 12.0)
        return f0, t, spans

    f0b, tb, sb = build(1.0)
    base = core.accent_separation(f0b, tb, sb, accented)
    for k in (0.80, 0.91, 1.25):
        f0k, tk, sk = build(k)
        got = core.accent_separation(f0k, tk, sk, accented)
        if abs(got - base) > 0.05:
            return check("accent_separation_duration_invariance", False,
                         f"rate {k}: {base:.4f} -> {got:.4f} st over "
                         f"{len(tb)} vs {len(tk)} frames (must be invariant)")
    return check("accent_separation_duration_invariance", True,
                 f"separation {base:.3f} st stable across rate "
                 f"0.80/0.91/1.25 (frame counts "
                 f"{len(build(0.8)[1])}/{len(tb)}/{len(build(1.25)[1])})")


def test_fe_tag_alignment():
    """INTEGRATION: the FE's tagged word count must equal the render's word
    event count. Two independent views of one word sequence, so disagreement
    means the parser is wrong.

    This control found TWO real parser bugs that had corrupted every accent
    metric in the project: an empty parenthetical on number-expansion words,
    and compound POS tags (noun_verb). The old parser dropped 17 words on
    NWS_Warning, misaligning labels from the first number onward.
    """
    try:
        from spfy4m.fe_tags import fe_tags
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        from tobi_map import TOM, EXE
    except Exception as e:                            # noqa: BLE001
        return check("fe_tag_alignment", False, f"cannot import: {e}")
    text = ("At 304 AM, Doppler radar indicated a severe thunderstorm "
            "capable of producing a tornado near Lady Lake.")
    _lab, ctl = fe_tags(text, EXE, TOM / "tom.vin", TOM / "tom8.vdb",
                        TOM / "tom.vcf")
    return check("fe_tag_alignment", ctl["ok"],
                 f"FE tagged {ctl['n_tagged']} words, render emitted "
                 f"{ctl['n_events']} word events"
                 + ("" if ctl["ok"] else "  <- MISALIGNED"))


def test_repeat_noise_floor():
    """A known spread across repeated items must be recovered."""
    texts = ["a", "b", "a", "c", "b"]
    spans = [1.00, 2.00, 1.13, 3.0, 2.06]
    n, spread = core.repeat_noise_floor(texts, spans)
    return check("repeat_noise_floor", n == 2 and abs(spread - 0.13) < 1e-9,
                 f"{n} repeated groups, max spread {spread:.3f}s "
                 f"(true 0.130)")


def test_phn_words_parse():
    """A synthetic phoneme dump must yield exact word spans and slices.

    Guards the ONLY ASR-free word-alignment path. Includes a decoy line that
    looks like a word header but is not, because the parser is a regex and a
    loose one would silently invent boundaries.
    """
    import tempfile
    from pathlib import Path as _P
    text = "Tonight, partly cloudy."
    dump = "\n".join([
        "# some header",
        "# word 0 text_off=0 text_len=8",
        "ax 12 34",
        "# word 4000 text_off=9 text_len=6",
        "# words 9999 text_off=0 text_len=1",      # decoy: 'words', not 'word'
        "# word 9000 text_off=16 text_len=6",
    ])
    with tempfile.TemporaryDirectory() as d:
        p = _P(d) / "x.phn"
        p.write_text(dump, encoding="utf-8")
        raw = core.phn_words(p)
        pairs = core.phn_words(p, text=text)
    ok = (raw == [(0, 0, 8), (4000, 9, 6), (9000, 16, 6)]
          and [w for w, _s in pairs] == ["Tonight,", "partly", "cloudy"]
          and [s for _w, s in pairs] == [0, 4000, 9000])
    return check("phn_words_parse", ok,
                 f"{len(raw)} words (expect 3, decoy rejected): "
                 f"{[w for w, _s in pairs]}")


def test_pearson_known():
    """Exact cases: perfect line, perfect anti-line, and n<3 undefined."""
    xs = [1.0, 2.0, 3.0, 4.0, 5.0]
    up = core.pearson(xs, [2.0, 4.0, 6.0, 8.0, 10.0])
    dn = core.pearson(xs, [10.0, 8.0, 6.0, 4.0, 2.0])
    flat = core.pearson(xs, [7.0] * 5)          # zero variance -> undefined
    short = core.pearson([1.0, 2.0], [1.0, 2.0])
    return check("pearson_known",
                 abs(up - 1.0) < 1e-12 and abs(dn + 1.0) < 1e-12
                 and flat is None and short is None,
                 f"up={up:.3f} down={dn:.3f} flat={flat} n2={short}")


def test_permutation_null_separates():
    """THE TEST THAT MUST BE ABLE TO FAIL.

    A real linear relation must come back p<0.01; INDEPENDENT data of the
    same shape must NOT. If the null cannot reject random pairing it is
    worthless as a control, and it is the control that decided the Wayback
    text pairing was real ([[reference_wayback_text_recovery]]).
    """
    rng = np.random.default_rng(23)
    n = 40
    xs = list(rng.uniform(1000, 8000, n))
    real_y = [x * 0.02 + rng.normal(0, 20) for x in xs]     # genuinely linked
    rand_y = list(rng.uniform(50, 400, n))                   # independent
    a = core.permutation_null(xs, real_y, n_perm=1000, seed=1)
    b = core.permutation_null(xs, rand_y, n_perm=1000, seed=1)
    return check("permutation_null_separates",
                 a["p"] < 0.01 and b["p"] > 0.05,
                 f"linked p={a['p']:.4f} (r={a['real']:+.3f}), "
                 f"independent p={b['p']:.3f} (r={b['real']:+.3f})")


def test_dtw_recovers_known_warp():
    """A warp we CONSTRUCTED must be recovered, and a pause must read as a
    pause.

    Two cases, because they are the two things the S4 probe needs to tell
    apart and a map that confuses them would misplace every slot:

      uniform  -- b is a 1.10x time-stretched copy of a (the S4/S3 duration
                  ratio). The recovered map must track 1.10x, and dtw_slope
                  must report ~1.10 THROUGHOUT.
      gap      -- b is a verbatim copy of a with 0.5 s of silence spliced into
                  the middle. Total duration also grows, but the slope must
                  stay ~1.0 in speech and spike at the splice. If these two
                  come back looking alike, the instrument cannot support the
                  claim that S4 differs in pauses rather than in rate.
    """
    sr, dur = core.SR, 4.0
    t = np.arange(int(sr * dur)) / sr
    rng = np.random.default_rng(11)
    # Varied content: DTW on a stationary tone is meaningless.
    f = 120 + 40 * np.sin(2 * np.pi * 0.7 * t)
    x = np.sin(2 * np.pi * np.cumsum(f) / sr) * (
        0.4 + 0.6 * np.abs(np.sin(2 * np.pi * 1.3 * t)))
    x += 0.01 * rng.standard_normal(len(x))

    from scipy import signal as _sig
    k = 1.10
    y_uni = _sig.resample_poly(x, int(round(k * 100)), 100)
    mid = len(x) // 2
    y_gap = np.concatenate([x[:mid], np.zeros(int(0.5 * sr)), x[mid:]])

    def feats(v):
        f_, _t = core.rms_envelope(v, sr, frame=0.020, hop=0.010)
        m = np.log(f_ + 1e-8)[:, None]
        return (m - m.mean(0)) / (m.std(0) + 1e-8)

    fa = feats(x)
    mu = core.dtw_map(fa, feats(y_uni), band=120)
    mg = core.dtw_map(fa, feats(y_gap), band=120)
    n = len(fa)
    # End-to-end factor, measured over the middle 80% to skip edge effects.
    lo, hi = int(0.1 * n), int(0.9 * n)
    k_uni = (mu[hi] - mu[lo]) / (hi - lo)
    su = core.dtw_slope(mu, win=30)[lo:hi]
    sg = core.dtw_slope(mg, win=30)[lo:hi]
    uni_flat = float(np.percentile(su, 90) - np.percentile(su, 10))
    gap_spike = float(np.percentile(sg, 98))
    gap_typ = float(np.median(sg))
    ok = (abs(k_uni - k) < 0.06 and uni_flat < 0.25
          and abs(gap_typ - 1.0) < 0.15 and gap_spike > 1.5)
    return check("dtw_recovers_known_warp", ok,
                 f"uniform 1.10x -> measured {k_uni:.3f}, slope spread "
                 f"{uni_flat:.2f}; gap -> median slope {gap_typ:.2f} "
                 f"with p98 spike {gap_spike:.2f}")


def test_matched_rate_null_separates():
    """THE RATE NULL MUST ALSO BE ABLE TO FAIL.

    Three matrices of identical shape and identical marginals-by-construction:

      linked   -- the diagonal hits, off-diagonal rarely does. p must be tiny.
      chance   -- hits scattered at random. p must NOT be significant.
      biased   -- some ROWS hit almost everything, and the diagonal inherits
                  that. This is the case analytic chance (1/N) cannot see and
                  the whole reason this null exists: a high hit rate produced
                  by a per-model bias rather than by the pairing. The null
                  must decline to call it real.
    """
    rng = np.random.default_rng(7)
    n = 60
    linked = (rng.random((n, n)) < 0.05).astype(float)
    np.fill_diagonal(linked, 1.0)
    chance = (rng.random((n, n)) < 0.30).astype(float)
    hot = rng.random(n) < 0.5                       # rows that win regardless
    biased = (rng.random((n, n)) < np.where(hot, 0.9, 0.05)[:, None]
              ).astype(float)
    a = core.matched_rate_null(linked, n_perm=2000, seed=1)
    b = core.matched_rate_null(chance, n_perm=2000, seed=1)
    c = core.matched_rate_null(biased, n_perm=2000, seed=1)
    return check("matched_rate_null_separates",
                 a["p"] < 0.01 and b["p"] > 0.05 and c["p"] > 0.05,
                 f"linked {a['real']:.0%} p={a['p']:.4f}; "
                 f"chance {b['real']:.0%} p={b['p']:.3f}; "
                 f"row-biased {c['real']:.0%} p={c['p']:.3f}")


def test_audio_format_roundtrip():
    """ffprobe must report back the sample rate and channels we wrote.

    Guards the filter that separates CRS output from human recordings purely
    on encoding -- if this drifts, that triage silently mislabels.
    """
    import tempfile
    from pathlib import Path as _P
    import soundfile as sf
    sr = 16000
    x = 0.1 * np.sin(2 * np.pi * 220 * np.arange(sr) / sr)
    with tempfile.TemporaryDirectory() as d:
        p = _P(d) / "fmt.wav"
        sf.write(str(p), x, sr)
        info = core.audio_format(p)
        missing = core.audio_format(_P(d) / "nope.wav")
    if not info:
        return check("audio_format_roundtrip", False,
                     "ffprobe unavailable or unreadable")
    return check("audio_format_roundtrip",
                 info["sr"] == sr and info["ch"] == 1
                 and abs(info["secs"] - 1.0) < 0.05 and missing == {},
                 f"sr={info['sr']} ch={info['ch']} "
                 f"secs={info['secs']:.2f} missing->{missing}")


# ------------------------------------------------------------------------
def main():
    print("spfy4m synthetic ground-truth selftest")
    print("=" * 66)
    tests = [test_silence_recovery, test_rate_recovery,
             test_padding_bias_is_real, test_f0_recovery,
             test_octave_cleaner, test_shape_distance,
             test_contour_norm_duration_invariance,
             test_repeat_noise_floor,
             test_accent_separation_duration_invariance,
             test_fe_tag_alignment,
             test_phn_words_parse, test_pearson_known,
             test_permutation_null_separates,
             test_dtw_recovers_known_warp,
             test_matched_rate_null_separates, test_audio_format_roundtrip]
    for t in tests:
        try:
            t()
        except Exception as e:                       # noqa: BLE001
            check(t.__name__, False, f"EXCEPTION {type(e).__name__}: {e}")
    n_ok = sum(1 for _n, ok, _d in _results if ok)
    print("=" * 66)
    print(f"{n_ok}/{len(_results)} passed")
    return 0 if n_ok == len(_results) else 1


if __name__ == "__main__":
    sys.exit(main())
