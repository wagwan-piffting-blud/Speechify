"""Side-by-side view of ONE spfy render against up to five off-air originals.

This replaces the throwaway pair `/home/wags/ctmp/corpus_find.py` (which printed hits
but pulled nothing) and `/home/wags/ctmp/corpus_pull.py` (which pulled clips but chose
them by SNR alone and never aligned them), plus `/home/wags/ctmp/lookat.py` (which drew
a picture but time-NORMALISED the rows, so nothing in one row lined up with
anything in another). All three are folded in here, with the parts that were
wrong replaced rather than carried over.

WHAT THIS IS FOR
----------------
A pronunciation or rhythm complaint ("radar is wrong") cannot be settled by a
scalar. It is settled by looking at the same word in our render and in several
real broadcasts and seeing what differs. That needs three things the old tools
did not have together:

  1. REFERENCES CHOSEN ON EVIDENCE, not on one number. `search` grades every
     candidate cue on cleanliness, rejects Whisper junk with named tests, and
     picks a set that SPANS YEARS and offices, because per-office pace varies
     2.41x and a single-office sample is a judgement about that office.
  2. REAL ALIGNMENT. Every row -- ours included -- is force-aligned to the
     SAME known word sequence with the SAME instrument, so a difference
     between rows cannot be an artefact of processing one arm differently.
     Anchors pair by word index; no fuzzy matching.
  3. A MEASURED RESOLUTION LIMIT. `build` scores the aligner against the
     engine's own exact word marks ON THE TEXT BEING STUDIED and writes that
     number into the manifest. It is printed on the plot. Nothing smaller than
     it may be read off the picture.

⚠ WHAT IT CANNOT DO. The references are OFF-AIR -- through a transmitter and a
receiver -- and our render is clean 8 kHz. The channel dominates timbre and the
project's own record is that it defeated every attempt to simulate it. So:

  - Timing and F0 comparisons are fair: a channel does not move a word onset
    or transpose a pitch.
  - Amplitude, spectral tilt and formant comparisons are NOT fair across the
    ours/reference boundary. They are fair BETWEEN references.
  - `sweep` therefore scores only channel-robust quantities, and prints the
    reference-to-reference spread beside every one of them so a variant that
    lands inside the references' own scatter is reported as indistinguishable
    rather than as a match.

USAGE
-----
    python ab_view.py search --phrase "This is a radar indicated threat"
    python ab_view.py build  --phrase "This is a radar indicated threat" \\
                             --out /home/wags/ctmp/ab/radar --n 5
    python ab_view.py plot   --dir /home/wags/ctmp/ab/radar --zoom radar --view both
    python ab_view.py sweep  --dir /home/wags/ctmp/ab/radar --word radar

`build` writes a manifest; `plot` and `sweep` read it, so the expensive parts
(clip extraction, forced alignment) happen once.
"""
import argparse
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import fa_align                                                  # noqa: E402

TOOLS = Path(__file__).resolve().parent
REPO = TOOLS.parent.parent.parent
DB = TOOLS.parent / "data" / "corpus.db"
TOM = REPO / "en-US" / "tom"
EXE = Path(r"/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth")
FE_EXE = Path(r"/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_fe_text2tagged.exe")
VIN, VDB, VCF = TOM / "tom.vin", TOM / "tom8.vdb", TOM / "tom.vcf"

SR = 8000                      # engine rate; every analysis runs here
PAD_MS = 220                   # air kept around a cue -- its bounds are Whisper's
MAX_REFS = 5


# ------------------------------------------------------------------ text ---
def norm(s):
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", (s or "").lower()).split())


def words_of(phrase):
    return norm(phrase).split()


# --------------------------------------------------------------- corpus ----
CUE_SQL = """
SELECT c.id, c.state, c.basename, c.year, c.audio_path, c.start_ms, c.end_ms,
       c.dur_ms, c.text,
       f.snr_db, f.bandwidth_hz, f.clip_rate, f.hum_db, f.tier_listen,
       f.dropout_per_min,
       q.rms, q.pw_voiced_frac, q.pw_oct_jump_rate, q.f0_agree_cents,
       q.pw_f0_med_hz
FROM cues c
LEFT JOIN file_quality f ON f.audio_path = c.audio_path
LEFT JOIN cue_quality  q ON q.cue_id     = c.id
WHERE c.speaker = ? AND c.text IS NOT NULL
"""
COLS = ("id state basename year audio_path start_ms end_ms dur_ms text "
        "snr_db bandwidth_hz clip_rate hum_db tier_listen dropout_per_min "
        "rms voiced_frac oct_jump f0_agree f0_med").split()

TIER = {"A": 1.0, "B": 0.70, "C": 0.35, "F": 0.0}


def _f(v, default=None):
    """Float or `default`. sqlite hands back -inf for a silent file's SNR."""
    if v is None:
        return default
    v = float(v)
    return default if not np.isfinite(v) else v


def clean_parts(c):
    """Named 0..1 cleanliness components. Kept separate and stored in the
    manifest so a ranking can be audited instead of taken on faith."""
    snr = _f(c["snr_db"], 0.0)
    bw = _f(c["bandwidth_hz"], 0.0)
    hum = _f(c["hum_db"], 0.0)
    clip = _f(c["clip_rate"], 0.0)
    return {
        "snr": float(np.clip((snr - 10.0) / 25.0, 0.0, 1.0)),
        "bw": float(np.clip(bw / 8000.0, 0.0, 1.0)),
        "hum": float(1.0 - np.clip((hum + 15.0) / 45.0, 0.0, 1.0)),
        "clip": 1.0 if clip <= 1e-3 else 0.0,
        "tier": TIER.get(c["tier_listen"], 0.35),
    }


def clean_score(c):
    p = clean_parts(c)
    return (0.35 * p["snr"] + 0.25 * p["bw"] + 0.15 * p["hum"]
            + 0.10 * p["clip"] + 0.15 * p["tier"])


def junk_flags(c, med_dur, med_f0, dup):
    """Named reasons a Whisper-derived cue must not be used as a reference.

    Every threshold is read off the hit set itself, not from a constant: the
    same tool has to work for a phrase that is twice as long or spoken by a
    different office, and a hardcoded duration window would silently reject
    those instead of the junk.

    `text` is not tested here -- `search` already required an EXACT normalised
    match, which is the strongest junk filter available and the reason the
    remaining ones can be loose.
    """
    bad = []
    dur = _f(c["dur_ms"], 0.0)
    if med_dur > 0 and not (0.65 * med_dur <= dur <= 1.55 * med_dur):
        bad.append(f"dur {dur:.0f}ms vs {med_dur:.0f} median")
    f0 = _f(c["f0_med"])
    if f0 and med_f0 > 0 and abs(1200.0 * np.log2(f0 / med_f0)) > 350.0:
        # 350 cents is a quarter of an octave -- comfortably inside a real
        # octave error (1200) and outside Tom's decade-long 113-125 Hz drift.
        bad.append(f"f0 {f0:.0f}Hz vs {med_f0:.0f} median")
    oj = _f(c["oct_jump"], 0.0)
    if oj > 0.005:
        bad.append(f"octave jumps {oj:.3f}")
    ag = _f(c["f0_agree"])
    if ag is not None and ag > 250.0:
        bad.append(f"pyworld/crepe disagree {ag:.0f}c")
    if dup:
        bad.append("duplicate cue (whisper repeat)")
    if not os.path.exists(c["audio_path"]):
        bad.append("audio file missing")
    return bad


def search(phrase, speaker="Tom", db=DB):
    """Every cue whose normalised text IS the phrase, graded and flagged."""
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    rows = con.execute(CUE_SQL, (speaker,)).fetchall()
    con.close()
    want = norm(phrase)
    hits = []
    for r in rows:
        c = dict(zip(COLS, r))
        if norm(c["text"]) != want:
            continue
        hits.append(c)
    if not hits:
        return []

    med_dur = float(np.median([_f(h["dur_ms"], 0.0) for h in hits]))
    f0s = [_f(h["f0_med"]) for h in hits]
    f0s = [v for v in f0s if v]
    med_f0 = float(np.median(f0s)) if f0s else 0.0

    # A whisper repeat loop emits the same text twice inside the same file at
    # nearly the same instant. Keep the earlier one, flag the rest.
    seen = {}
    for h in sorted(hits, key=lambda x: (x["audio_path"], x["start_ms"] or 0)):
        k = h["audio_path"]
        prev = seen.get(k)
        h["_dup"] = bool(prev is not None
                         and abs((h["start_ms"] or 0) - prev) < 3000)
        if not h["_dup"]:
            seen[k] = h["start_ms"] or 0

    for h in hits:
        h["clean_parts"] = clean_parts(h)
        h["clean"] = clean_score(h)
        h["junk"] = junk_flags(h, med_dur, med_f0, h.pop("_dup"))
        h["usable"] = not h["junk"]
    hits.sort(key=lambda x: -x["clean"])
    return hits


def pick_spread(hits, n=MAX_REFS):
    """Best-quality usable cues, chosen to SPAN YEARS first, offices second.

    Quality-only selection reliably returns several clips from one loud
    station in one season, which answers a question about that station.
    """
    ok = [h for h in hits if h["usable"]]
    chosen, years, states = [], set(), set()
    for h in ok:                                   # one per year, best first
        if len(chosen) >= n:
            break
        if h["year"] in years:
            continue
        chosen.append(h)
        years.add(h["year"])
        states.add(h["state"])
    for h in ok:                                   # then widen offices
        if len(chosen) >= n:
            break
        if h in chosen or h["state"] in states:
            continue
        chosen.append(h)
        states.add(h["state"])
    for h in ok:                                   # then simply the best left
        if len(chosen) >= n:
            break
        if h not in chosen:
            chosen.append(h)
    chosen.sort(key=lambda h: (h["year"] or 0, h["state"] or ""))
    return chosen


# ---------------------------------------------------------------- audio ----
def read_wav(path, sr=SR):
    with wave.open(str(path), "rb") as w:
        rate, nch, sw = w.getframerate(), w.getnchannels(), w.getsampwidth()
        raw = w.readframes(w.getnframes())
    if sw != 2:
        raise RuntimeError(f"{path}: expected 16-bit PCM, got {sw * 8}-bit")
    x = np.frombuffer(raw, dtype="<i2").astype(np.float64)
    if nch > 1:
        x = x.reshape(-1, nch).mean(1)
    if rate != sr:
        from scipy.signal import resample_poly
        g = np.gcd(int(rate), int(sr))
        x = resample_poly(x, sr // g, rate // g)
    return x


def write_wav(path, x, sr=SR):
    y = np.clip(np.round(x), -32768, 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(y.tobytes())


def extract(cand, dest, pad_ms=PAD_MS):
    """Cue span + air, mono 16-bit at the ENGINE rate.

    Resampling here rather than at read time means the forced aligner and the
    plot see byte-identical material, and the clip on disk is the clip that
    was measured.
    """
    ss = max(0.0, (cand["start_ms"] - pad_ms) / 1000.0)
    to = (cand["end_ms"] + pad_ms) / 1000.0
    r = subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", cand["audio_path"],
         "-ss", f"{ss:.3f}", "-to", f"{to:.3f}", "-ac", "1", "-ar", str(SR),
         "-c:a", "pcm_s16le", str(dest)],
        capture_output=True, text=True, check=False)
    if r.returncode != 0 or not os.path.exists(dest):
        return False, r.stderr.strip()[:160]
    return True, ""


def rms(x):
    return float(np.sqrt(np.mean(x * x))) if len(x) else 0.0


def level_match(path, target=4000.0, peak_max=30000.0):
    """Equalise loudness across rows.

    Not cosmetic: the pulled clips span rms 660..10800 and ours sits near
    8000, so an un-levelled stack invites a judgement about volume. Gain is
    capped so a quiet clip cannot be pushed into clipping.
    """
    x = read_wav(path)
    r = rms(x)
    if r <= 1.0:
        return 1.0
    g = target / r
    pk = float(np.abs(x).max()) * g
    if pk > peak_max:
        g *= peak_max / pk
    write_wav(path, x * g)
    return g


# --------------------------------------------------------------- render ----
def render(text, out_wav, env_extra=None, word_events=True):
    """-> (engine word-start samples or [], stderr). Env is cleared of every
    SPFY_ variable first so an exported knob cannot silently colour a run."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    wev = None
    if word_events:
        wev = Path(str(out_wav) + ".wev")
        env["SPFY_WORD_EVENTS_FILE"] = str(wev)
    if env_extra:
        env.update(env_extra)
    r = subprocess.run([str(EXE), str(VIN), str(VDB), str(VCF), text,
                        str(out_wav)], capture_output=True, text=True,
                       env=env, check=False)
    marks = []
    if wev and wev.exists():
        marks = [int(l.split()[0]) for l in
                 wev.read_text(encoding="utf-8").splitlines() if l.split()]
    return marks, r.stderr


def fe_tagged(text):
    """The FE's own tagged output -- the pronunciation as the engine sees it,
    with no acoustics in the loop. ⚠ plain-text path only: this exe does not
    expand inline `\\![...]` escapes."""
    r = subprocess.run([str(FE_EXE), "--pipe"], input=text + "\n",
                       capture_output=True, text=True, check=False)
    for line in r.stdout.splitlines():
        if line.startswith("#{"):
            return line.strip()
    return ""


_TAGGED_W = re.compile(r"<(\S+) \((?:\?d|\d+),(\d+)\) ([a-z_]+),(\d+) "
                       r"\[(.*?)\] ?>")


def tagged_words(stderr_text):
    """[(word, pos, level, phones)] from a render's own tagged dump.

    Reads whichever line the run produced: plain text comes out of the hosted
    FE as `[fe_host_emu] tagged output (N bytes): ...`, an inline-markup text
    is assembled by build_inline_mixed_tagged and dumped as `[etags] tagged:`.
    Needs SPFY_ETAGS_DUMP=1 on the render.
    """
    line = ""
    for l in stderr_text.splitlines():
        if "tagged output" in l or l.strip().startswith("[etags] tagged:"):
            line = l.split(":", 1)[1] if ":" in l else l
    return [(w, pos, int(lv), " ".join(re.sub(r"\(p\d+\)", "", b).split()))
            for w, _n, pos, lv, b in _TAGGED_W.findall(line)]


def fe_word(tagged, word):
    m = re.search(r"<" + re.escape(word.lower()) + r"\(\d+,\d+\)[^\[]*\[(.*?)\]>",
                  tagged)
    if not m:
        return ""
    body = re.sub(r"\(p\d+\)", "", m.group(1))
    return " ".join(body.split())


# ------------------------------------------------------------ alignment ----
def align_all(wavs, words):
    """{path: [(word_index, start_sample, end_sample)]} -- one model load."""
    return {k: [tuple(int(v) for v in s) for s in spans]
            for k, spans in fa_align.align_many([str(w) for w in wavs],
                                                words).items()}


def aligner_floor(text, tmpdir):
    """Score the aligner against the engine's exact marks ON THIS TEXT.

    Alignment error is not constant across texts, so the number that bounds
    what may be read off the plot has to be taken on the material being
    studied. Returns (scatter_ms, systematic_offset_ms, n) -- the SCATTER is
    the limit, because a constant lead cancels between two aligned rows.
    """
    tmpdir = Path(tmpdir)
    tmpdir.mkdir(parents=True, exist_ok=True)
    wav = tmpdir / "floor.wav"
    marks, _ = render(text, wav)
    words = words_of(text)
    if len(marks) != len(words):
        return None, None, 0
    spans = align_all([wav], words)[str(wav)]
    signed = np.array([(s - marks[wi]) for wi, s, _e in spans],
                      dtype=float) / SR * 1000.0
    off = float(np.median(signed))
    return float(np.median(np.abs(signed - off))), off, len(signed)


def affine_map(src_spans, dst_spans):
    """Least-squares (a, b) with dst ≈ a*src + b over shared word anchors.

    Rhythm-PRESERVING: one global rate and one global shift, so a pause that
    differs between two rows still shows as a difference instead of being
    absorbed by the mapping. That is the point -- inter-word silence is the
    one confirmed S3/S4 engine difference and a per-word warp would erase it.
    """
    ds = {w: (s, e) for w, s, e in src_spans}
    dd = {w: (s, e) for w, s, e in dst_spans}
    xs, ys = [], []
    for w in sorted(set(ds) & set(dd)):
        xs += [ds[w][0], ds[w][1]]
        ys += [dd[w][0], dd[w][1]]
    if len(xs) < 4:
        return 1.0, 0.0, 0
    a, b = np.polyfit(np.array(xs, float), np.array(ys, float), 1)
    return float(a), float(b), len(xs) // 2


def warp_map(src_spans, dst_spans, n_src, n_dst):
    """Piecewise-linear through every anchor: identical words land at identical
    x. Destroys the rhythm difference on purpose -- use it when the question is
    what happens INSIDE a word, not between words."""
    ds = {w: (s, e) for w, s, e in src_spans}
    dd = {w: (s, e) for w, s, e in dst_spans}
    xs, ys = [0.0], [0.0]
    for w in sorted(set(ds) & set(dd)):
        xs += [float(ds[w][0]), float(ds[w][1])]
        ys += [float(dd[w][0]), float(dd[w][1])]
    xs.append(float(n_src))
    ys.append(float(n_dst))
    xs, ys = np.asarray(xs), np.maximum.accumulate(np.asarray(ys))
    keep = np.concatenate(([True], np.diff(xs) > 0))
    return xs[keep], ys[keep]


# ------------------------------------------------------------- features ----
def envelope(x, win=240, hop=40):
    n = max(1, (len(x) - win) // hop + 1)
    idx = np.arange(win)[None, :] + (np.arange(n) * hop)[:, None]
    idx = np.clip(idx, 0, len(x) - 1)
    return np.sqrt(np.mean(x[idx] ** 2, axis=1)), hop


def f0_praat(x, hop=40, fmin=70.0, fmax=300.0):
    """(f0 with NaN where unvoiced, t of first frame). Praat's autocorrelation
    tracker via parselmouth -- chosen over the hand-rolled NCCF because that
    one scored 95 cents median with octave errors in its top decile."""
    import parselmouth
    snd = parselmouth.Sound(x / 32768.0, sampling_frequency=SR)
    p = snd.to_pitch(time_step=hop / float(SR), pitch_floor=fmin,
                     pitch_ceiling=fmax)
    v = p.selected_array["frequency"].astype(np.float64)
    v[v == 0.0] = np.nan
    return v, float(p.t1)


def f2_track(x, fmax=3800.0, step=0.010):
    """(t_seconds, F2 in Hz with NaN where untracked). Burg LPC via praat.

    ⚠ SCOPE. Formant AMPLITUDE is not comparable between our clean render and
    an off-air recording -- the link's response sits on top of it. Formant
    FREQUENCY is, provided the formant lies inside the link's passband: a
    band-limited channel attenuates a resonance, it does not move it. Every
    reference this tool selects reports `bandwidth_hz` and the plot prints it;
    a row whose bandwidth is below the formant being read must be discarded,
    which is why `word_stats` records F2 only when the row can carry it.
    """
    import parselmouth
    snd = parselmouth.Sound(x / 32768.0, sampling_frequency=SR)
    f = snd.to_formant_burg(time_step=step, max_number_of_formants=5,
                            maximum_formant=fmax)
    ts = np.arange(f.get_number_of_frames()) * f.time_step + f.t1
    v = np.array([f.get_value_at_time(2, t) for t in ts], dtype=float)
    return ts, v


def word_stats(x, span, f0=None, t1=0.0, hop=40, ref_hz=None, f2=None):
    """Channel-robust description of ONE word.

    Every quantity here survives a transmitter:
      dur_ms       a channel does not move a word boundary
      f0_delta_st  second half minus first half, in SEMITONES -- a ratio, so
                   any fixed gain or filter cancels
      f0_peak_pos  where in the word the pitch peak sits, 0..1
      e_centroid   where the energy sits, 0..1. Weakest of the four: a
                   band-limited channel does move it slightly, so it is
                   reported but never read alone.
    `ref_hz` normalises F0 to the row's own median so two speakers-of-record
    at different levels stay comparable.
    """
    s, e = span
    s, e = max(0, s), min(len(x), e)
    if e - s < SR // 50:
        return None
    seg = x[s:e]
    env, _ = envelope(seg, win=min(240, max(40, (e - s) // 4)), hop=hop)
    if len(env) < 4:
        return None
    p = np.arange(len(env)) / max(len(env) - 1, 1)
    cen = float(np.sum(p * env) / max(np.sum(env), 1e-9))

    out = {"dur_ms": (e - s) / SR * 1000.0, "e_centroid": cen}

    # Deepest interior energy minimum. For a word built round a stop -- radar's
    # /d/, indicated's /k/ -- that IS the closure, and it is visible in every
    # panel of the zoom plot, so the number can be checked against the picture
    # rather than believed. Timing, so the channel does not touch it. Confined
    # to 20..80% because a word edge always looks like a minimum.
    if len(env) >= 8:
        a, b = int(0.20 * len(env)), int(0.80 * len(env))
        if b > a + 1:
            k = a + int(np.argmin(env[a:b]))
            out["closure_ms"] = float(k) / max(len(env) - 1, 1) * out["dur_ms"]
            out["syl2_frac"] = 1.0 - out["closure_ms"] / out["dur_ms"]

    # F2 across the FIRST syllable only (up to the closure). For radar that is
    # the /eɪ/, and how far F2 travels through it is the diphthong's shape --
    # the pronunciation question, measured rather than eyeballed off a
    # spectrogram.
    if f2 is not None and "closure_ms" in out:
        ts, v = f2
        s1 = s / SR + 0.010
        s2 = s / SR + out["closure_ms"] / 1000.0 - 0.010
        m = (ts >= s1) & (ts <= s2) & np.isfinite(v)
        if np.count_nonzero(m) >= 5:
            seg2 = v[m]
            q = max(1, len(seg2) // 4)
            out["f2_start"] = float(np.median(seg2[:q]))
            out["f2_end"] = float(np.median(seg2[-q:]))
            out["f2_rise"] = out["f2_end"] - out["f2_start"]
            out["f2_max"] = float(np.max(seg2))
    if f0 is None:
        return out
    i0 = int(round((s / SR - t1) * SR / hop))
    i1 = int(round((e / SR - t1) * SR / hop))
    i0, i1 = max(0, i0), min(len(f0), i1)
    seg_f0 = f0[i0:i1]
    if np.count_nonzero(~np.isnan(seg_f0)) < 6:
        return out
    half = len(seg_f0) // 2
    a = np.nanmedian(seg_f0[:half])
    b = np.nanmedian(seg_f0[half:])
    if np.isfinite(a) and np.isfinite(b) and a > 0 and b > 0:
        out["f0_delta_st"] = float(1200.0 * np.log2(b / a) / 100.0)
    k = np.nanargmax(seg_f0)
    out["f0_peak_pos"] = float(k / max(len(seg_f0) - 1, 1))
    if ref_hz:
        out["f0_med_st"] = float(1200.0 * np.log2(
            np.nanmedian(seg_f0) / ref_hz) / 100.0)
    return out


# ---------------------------------------------------------------- build ----
def build(args):
    out = Path(args.out)
    if out.exists() and args.clean:
        shutil.rmtree(out)
    out.mkdir(parents=True, exist_ok=True)

    hits = search(args.phrase, args.speaker)
    if not hits:
        print(f"no cue matches {args.phrase!r} exactly -- nothing to build")
        return 1
    usable = [h for h in hits if h["usable"]]
    print(f"{len(hits)} exact matches, {len(usable)} usable "
          f"({len(hits) - len(usable)} rejected as junk)")

    chosen = pick_spread(usable, min(args.n, MAX_REFS))
    words = words_of(args.phrase)
    text = args.text or (args.phrase.rstrip(".") + ".")

    rows = []
    ours = out / "ours.wav"
    marks, err = render(text, ours, env_extra={"SPFY_ETAGS_DUMP": "1"},
                        word_events=True)
    if not ours.exists():
        print(f"render failed:\n{err[-800:]}")
        return 1
    g = level_match(ours)
    rows.append({"label": "ours", "wav": str(ours), "kind": "ours",
                 "text": text, "engine_marks": marks, "gain": g})

    for i, c in enumerate(chosen, 1):
        name = (f"ref{i}_{re.sub(r'[^A-Za-z]', '', c['state'] or 'x')[:2].upper()}"
                f"_{c['year']}_snr{_f(c['snr_db'], 0):.0f}"
                f"_bw{_f(c['bandwidth_hz'], 0):.0f}.wav")
        dest = out / name
        ok, why = extract(c, dest)
        if not ok:
            print(f"  -- ffmpeg failed for cue {c['id']}: {why}")
            continue
        g = level_match(dest)
        rows.append({"label": name[:-4], "wav": str(dest), "kind": "ref",
                     "gain": g, "cue": {k: c[k] for k in
                                        ("id", "state", "basename", "year",
                                         "audio_path", "start_ms", "end_ms",
                                         "dur_ms", "snr_db", "bandwidth_hz",
                                         "hum_db", "tier_listen", "f0_med")},
                     "clean": c["clean"], "clean_parts": c["clean_parts"]})

    scatter, off, n = aligner_floor(text, out / "_floor")
    if scatter is None:
        print("⚠ could not measure the aligner floor (engine word events did "
              "not pair with the word list) -- the plot will say so")
    else:
        print(f"aligner floor on THIS text: scatter {scatter:.1f} ms "
              f"(systematic {off:+.1f} ms, n={n})")

    spans = align_all([r["wav"] for r in rows], words)
    for r in rows:
        sp = spans.get(r["wav"], [])
        r["spans"] = sp
        r["degenerate"] = sum(1 for _w, s, e in sp if e <= s)
        r["n_samples"] = len(read_wav(r["wav"]))

    man = {"phrase": args.phrase, "text": text, "words": words,
           "speaker": args.speaker, "sr": SR,
           "aligner_scatter_ms": scatter, "aligner_offset_ms": off,
           "aligner_n": n, "rows": rows,
           "n_exact": len(hits), "n_usable": len(usable),
           "rejected": [{"id": h["id"], "year": h["year"],
                         "state": h["state"], "why": h["junk"]}
                        for h in hits if not h["usable"]][:40],
           # BOTH forms, because they differ and the difference matters. The
           # standalone FE exe does not run the reduction pass the synth path
           # does, so it shows `is` as [.0 ih z] where the engine actually
           # says [.0 ix z] and `indicated` as [... t ax d] for [... dx ix d].
           # Quote `render_tagged` when asking what the engine said.
           "fe_tagged": fe_tagged(text),
           "render_tagged": tagged_words(err)}
    (out / "manifest.json").write_text(json.dumps(man, indent=1),
                                       encoding="utf-8")
    print(f"\n{len(rows)} rows -> {out}")
    for r in rows:
        d = f" ⚠ {r['degenerate']} degenerate span(s)" if r["degenerate"] else ""
        print(f"  {r['label']:44s} {r['n_samples'] / SR:5.2f}s{d}")
    if args.zoom_hint:
        print(f"\nFE says {args.zoom_hint!r} is "
              f"{fe_word(man['fe_tagged'], args.zoom_hint)!r}")
    return 0


# ----------------------------------------------------------------- plot ----
def _minmax(x, t_ms, n_px):
    """Waveform reduced to pixel columns, keeping the EXTREMES of each column.

    Handing 17 000 points per row to matplotlib is both slow and a lie: the
    renderer then drops samples arbitrarily, so a single-sample transient can
    vanish or double in height depending only on the figure width.
    """
    if len(x) <= n_px * 2:
        return t_ms, x, x
    k = len(x) // n_px
    m = x[:k * n_px].reshape(n_px, k)
    t = t_ms[:k * n_px].reshape(n_px, k).mean(1)
    return t, m.min(1), m.max(1)


def row_view(r, base, words, align, zoom_i, pad_ms):
    """-> (t_ms, signal, own_marks, base_marks) for one row, all on ONE axis.

    `own_marks` are this row's own word onsets after mapping; `base_marks` are
    our render's, drawn on every row so the residual after alignment is
    visible instead of assumed away. Under `warp` the two coincide by
    construction, which is exactly why warp must not be used to judge timing.
    """
    x = read_wav(r["wav"])
    sp = {w: (s, e) for w, s, e in r["spans"]}
    bs = {w: (s, e) for w, s, e in base["spans"]}

    if zoom_i is not None:
        if zoom_i not in sp:
            return None
        s, e = sp[zoom_i]
        pad = int(pad_ms * SR / 1000.0)
        lo, hi = max(0, s - pad), min(len(x), e + pad)
        t = (np.arange(lo, hi) - s) / SR * 1000.0     # ms from THIS onset
        return t, x[lo:hi], [(0.0, words[zoom_i]),
                             ((e - s) / SR * 1000.0, "/")], []

    to_ms = 1000.0 / SR
    if align == "warp" and r is not base:
        xs, ys = warp_map(base["spans"], r["spans"],
                          base["n_samples"], r["n_samples"])
        grid = np.arange(base["n_samples"], dtype=float)
        seg = np.interp(np.interp(grid, xs, ys), np.arange(len(x)), x)
        t = grid * to_ms
        own = [(bs[w][0] * to_ms, words[w]) for w in sorted(set(sp) & set(bs))]
    elif align == "affine" and r is not base:
        a, b, _ = affine_map(r["spans"], base["spans"])
        seg = x
        t = (np.arange(len(x)) * a + b) * to_ms
        own = [(( sp[w][0] * a + b) * to_ms, words[w]) for w in sorted(sp)]
    else:
        seg = x
        t = np.arange(len(x)) * to_ms
        own = [(sp[w][0] * to_ms, words[w]) for w in sorted(sp)]
    return t, seg, own, [(bs[w][0] * to_ms, words[w]) for w in sorted(bs)]


def plot(args):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    d = Path(args.dir)
    man = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    rows, words = man["rows"], man["words"]
    if args.ours:
        # Put any render in row 0 against the same five references -- a sweep
        # variant, an env-gated build, an older wav. Aligned here rather than
        # reused from the manifest so it goes through the same instrument.
        wav = str(Path(args.ours).resolve())
        sp = align_all([wav], words)[wav]
        rows = [{"label": Path(wav).stem, "wav": wav, "kind": "ours",
                 "spans": [tuple(int(v) for v in s) for s in sp],
                 "n_samples": len(read_wav(wav))}] + rows[1:]
    base = rows[0]
    zoom_i = None
    if args.zoom:
        z = norm(args.zoom)
        if z not in words:
            print(f"--zoom {args.zoom!r} is not one of {words}")
            return 1
        zoom_i = words.index(z)

    views = ("wave", "spec") if args.view == "both" else (args.view,)
    per = len(views)
    n = len(rows)
    fig, axes = plt.subplots(n * per, 1, sharex=True, squeeze=False,
                             figsize=(14, (2.0 if per == 1 else 3.0) * n))
    axes = axes[:, 0]

    drawn, lo_ms, hi_ms = [], [], []
    for ri, r in enumerate(rows):
        v = row_view(r, base, words, args.align, zoom_i, args.pad_ms)
        if v is None:
            print(f"  -- {r['label']}: no span for that word, row dropped")
            drawn.append(None)
            continue
        t, seg, own, bmk = v
        drawn.append((t, seg, own, bmk))
        speech = np.abs(seg) > 0.02 * (np.abs(seg).max() or 1.0)
        if speech.any():
            lo_ms.append(t[np.argmax(speech)])
            hi_ms.append(t[len(speech) - 1 - np.argmax(speech[::-1])])

    pad = 60.0
    xlim = (min(lo_ms) - pad, max(hi_ms) + pad) if lo_ms else None
    scat = man.get("aligner_scatter_ms")

    for ri, r in enumerate(rows):
        if drawn[ri] is None:
            continue
        t, seg, own, bmk = drawn[ri]
        head = axes[ri * per]
        for k, vw in enumerate(views):
            ax = axes[ri * per + k]
            if vw == "wave":
                tt, lo_, hi_ = _minmax(seg, t, 2000)
                if lo_ is hi_:
                    # Short row: no decimation happened, so fill_between would
                    # have zero height and draw NOTHING. Two rows came out
                    # blank that way.
                    ax.plot(tt, hi_, lw=0.5, color="#3b6ea5")
                else:
                    ax.fill_between(tt, lo_, hi_, lw=0, color="#3b6ea5")
                env, hop = envelope(seg)
                te = np.interp(np.arange(len(env)) * hop + 120,
                               np.arange(len(t)), t)
                ax.plot(te, env, color="#d1495b", lw=0.9)
                ax.plot(te, -env, color="#d1495b", lw=0.9)
                lim = 1.05 * float(np.abs(seg).max() or 1.0)
                ax.set_ylim(-lim, lim)
                ax.set_yticks([])
            else:
                from scipy.signal import spectrogram
                f, ts, sxx = spectrogram(seg, fs=SR, nperseg=256,
                                         noverlap=224, scaling="spectrum")
                db = 10.0 * np.log10(np.maximum(sxx, 1e-8))
                ax.pcolormesh(t[0] + ts * 1000.0, f, db, cmap="magma",
                              vmin=np.percentile(db, 55),
                              vmax=np.percentile(db, 99.7), shading="nearest")
                ax.set_ylim(0, 4000)
                ax.set_ylabel("Hz", fontsize=7)
                ax.tick_params(labelsize=7)
            mc = "w" if vw == "spec" else "0.2"
            for mt, _lbl in bmk:                    # ours, on every row
                ax.axvline(mt, color="#2a9d8f", ls="-", lw=0.8, alpha=0.55)
            for mt, _lbl in own:                    # this row's own
                ax.axvline(mt, color=mc, ls="--", lw=0.9, alpha=0.9)

        if args.view in ("wave", "both"):
            y = head.get_ylim()[1]
            for mt, lbl in own:
                head.text(mt, y * 0.94, lbl, fontsize=8, ha="left", va="top",
                          color="0.1")
        tag = r["label"]
        if r["kind"] == "ref":
            c = r["cue"]
            tag += f"   [{c['state']} {c['year']}  snr {_f(c['snr_db'], 0):.0f} dB" \
                   f"  bw {_f(c['bandwidth_hz'], 0):.0f} Hz]"
        head.set_title(tag, fontsize=8, loc="left")
        head.grid(alpha=0.25)

    if xlim:
        axes[0].set_xlim(*xlim)
    ttl = (f"{man['phrase']}   ·   ours vs {len(rows) - 1} off-air   ·   "
           f"align={args.align if zoom_i is None else 'each row on its own '
                                                     'word onset'}")
    if scat:
        ttl += f"   ·   aligner floor {scat:.0f} ms — read nothing finer"
    if zoom_i is not None:
        ttl += f"   ·   ZOOM “{words[zoom_i]}”, x = ms from its onset"
    fig.suptitle(ttl, fontsize=10)
    fig.text(0.5, 0.006, "ms   ·   teal = OUR word onsets (same on every row)"
                         "   ·   dashed = that row's own",
             ha="center", fontsize=8, color="0.3")
    fig.tight_layout(rect=(0, 0.015, 1, 0.985))
    dest = Path(args.png or (d / ("view_%s%s_%s.png" % (
        args.view, "_" + norm(args.zoom) if args.zoom else "", args.align))))
    fig.savefig(dest, dpi=115)
    print(f"wrote {dest}")
    return 0


# ------------------------------------------------------------- coverage ----
def coverage(args):
    """"Is this word too long / does it sound spliced?" is half an inventory
    question, so the inventory search sits on the same command line as the
    acoustic one. Everything below is inventory.py."""
    import inventory
    phones, body = inventory.word_phones(args.word, args.sentence)
    for v in args.voices:
        inventory.report(v, phones, body, args)
    return 0


# --------------------------------------------------------------- report ----
def report(args):
    """Per-word durations and post-alignment onset residuals, as numbers.

    The picture shows where rows disagree; this says by how much, against the
    aligner's own measured scatter. A residual under that scatter is not a
    finding no matter how clearly it can be seen.
    """
    d = Path(args.dir)
    man = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    rows, words = man["rows"], man["words"]
    if getattr(args, "ours", None):
        # Any render can take row 0 against the same references — a sweep
        # variant, or another ENGINE entirely. It is aligned here, with the
        # same instrument, so the comparison stays symmetric.
        wav = str(Path(args.ours).resolve())
        sp = align_all([wav], words)[wav]
        rows = [{"label": Path(wav).stem, "wav": wav, "kind": "ours",
                 "spans": [tuple(int(v) for v in s) for s in sp],
                 "n_samples": len(read_wav(wav))}] + rows[1:]
        man = dict(man, rows=rows, render_tagged=[])
    base = rows[0]
    scat = man.get("aligner_scatter_ms") or 0.0
    to_ms = 1000.0 / SR

    def table(r):
        sp = {w: (s, e) for w, s, e in r["spans"]}
        return {w: ((e - s) * to_ms, s * to_ms) for w, (s, e) in sp.items()}

    bt = table(base)
    refs = [r for r in rows if r["kind"] == "ref"]
    rt = [table(r) for r in refs]

    print(f"aligner scatter on this text: {scat:.1f} ms — nothing below "
          f"~{2 * scat:.0f} ms is readable\n")
    print(f"{'word':12s} {'ours ms':>8s} {'refs median':>12s} {'ref sd':>7s} "
          f"{'ours/refs':>10s}   direction        verdict")
    verdicts = []
    for wi, w in enumerate(words):
        if wi not in bt:
            continue
        v = np.array([t[wi][0] for t in rt if wi in t], dtype=float)
        if len(v) < 2:
            continue
        m, s = float(np.median(v)), float(np.std(v, ddof=1))
        ours = bt[wi][0]
        ratio = ours / m if m else float("nan")
        # THREE yardsticks. The aligner's scatter (can the instrument see it?),
        # the spread ACROSS offices (do the references differ by this much
        # among themselves?), and a sign test — which matters because the
        # aligner quantises to ~20 ms frames, so a real 1-frame effect shows
        # as a tiny sd and a unanimous direction rather than as a large gap.
        lo = int(np.sum(v < ours - 1e-6))
        hi = int(np.sum(v > ours + 1e-6))
        # ⚠ TIES ARE NOT AGREEMENT. Counting only `v < ours` made four words
        # read "0/5 refs shorter" when the truth was that they were EQUAL, and
        # every one of them then looked unanimous.
        uni = (lo == len(v)) or (hi == len(v))
        sign_p = 2.0 ** (-(len(v) - 1)) if uni else 1.0
        readable = (abs(ours - m) > 2 * scat and abs(ours - m) > 2 * s)
        verdicts.append((w, ours, m, s, ratio, readable, lo, hi, len(v),
                         sign_p, uni))
        print(f"{w:12s} {ours:8.0f} {m:12.0f} {s:7.1f} {ratio:10.2f}   "
              f"{lo}v{hi} shorter/longer   "
              f"{'DIFFERENT' if readable else 'within noise'}")

    # Inter-word silence is the ONE confirmed engine-level S3/S4 difference in
    # this project, so the gaps get the same three tests the words do.
    print(f"\n{'gap after':12s} {'ours ms':>8s} {'refs median':>12s} "
          f"{'ref sd':>7s}   direction        verdict")
    gaps = []
    for wi, w in enumerate(words[:-1]):
        if wi not in bt or wi + 1 not in bt:
            continue
        og = bt[wi + 1][1] - (bt[wi][1] + bt[wi][0])
        v = np.array([t[wi + 1][1] - (t[wi][1] + t[wi][0])
                      for t in rt if wi in t and wi + 1 in t], dtype=float)
        if len(v) < 2:
            continue
        m, s = float(np.median(v)), float(np.std(v, ddof=1))
        lo = int(np.sum(v < og - 1e-6))
        hi = int(np.sum(v > og + 1e-6))
        readable = abs(og - m) > 2 * scat and abs(og - m) > 2 * s
        gaps.append((w, og, m, s, lo, hi, len(v), readable))
        print(f"{w:12s} {og:8.0f} {m:12.0f} {s:7.1f} {'':10s}   "
              f"{lo}v{hi} shorter/longer   "
              f"{'DIFFERENT' if readable else 'within noise'}")

    hot = [x for x in verdicts if x[5]]
    print(f"\n{len(hot)} of {len(verdicts)} WORDS differ by more than both the "
          f"instrument's resolution and the offices' own spread:")
    for w, ours, m, s, ratio, _rd, lo, hi, nn, p, uni in hot:
        tail = f", {max(lo, hi)}/{nn} one-sided (sign p={p:.3f})" if uni else ""
        print(f"  {w:12s} ours {ours:.0f} ms vs refs {m:.0f}±{s:.1f} "
              f"— {ratio:.2f}x{tail}")
    if not hot:
        print("  (none — every word is inside the references' own scatter)")

    hg = [g for g in gaps if g[7]]
    print(f"{len(hg)} of {len(gaps)} GAPS differ on the same two tests:")
    for w, og, m, s, lo, hi, nn, _ in hg:
        print(f"  after {w:10s} ours {og:.0f} ms vs refs {m:.0f}±{s:.1f} "
              f"({max(lo, hi)}/{nn} one-sided)")
    if not hg:
        print("  (none)")

    sug = [x for x in verdicts if not x[5] and x[10]]
    if sug:
        print("unanimous in direction but under the resolution floor — "
              "suggestive only, do not quote as a difference:")
        for w, ours, m, s, ratio, _rd, lo, hi, nn, p, _u in sug:
            print(f"  {w:12s} ours {ours:.0f} vs {m:.0f} "
                  f"({max(lo, hi)}/{nn} one-sided)")
    print("\nwhat the engine was told to say (its own tagged dump — this is "
          "the post-reduction form, not the FE exe's):")
    for word, pos, lv, phones in man.get("render_tagged", []):
        print(f"  {word:12s} {pos:10s} lv={lv}  {phones}")
    return 0


# ---------------------------------------------------------------- sweep ----
# SPR is one char per phone; `.N` opens a syllable at stress N. The table is
# spfy_synth.c:spr_to_arpabet. e=ey a=aa A=ae x=ax R=er H=ah.
DEFAULT_VARIANTS = {
    "radar": [
        ("fe_default", ".1re.2dar", "what the FE emits today: RAY-DAR, "
                                    "secondary stress on the second syllable"),
        ("unstressed", ".1re.0dar", "RAY-dar, second syllable unstressed"),
        ("schwa_r", ".1re.0dR", "RAY-der, r-coloured schwa"),
        ("ax_r", ".1re.0dxr", "RAY-duh-r"),
        ("ae_first", ".1rA.0dar", "RAD-ar"),
        ("both_primary", ".1re.1dar", "RAY-DAR, both syllables primary"),
        ("ah_second", ".1re.0dHr", "RAY-duhr with ah"),
    ],
}


def sweep(args):
    d = Path(args.dir)
    man = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    words, text = man["words"], man["text"]
    w = norm(args.word)
    if w not in words:
        print(f"--word {args.word!r} is not one of {words}")
        return 1
    wi = words.index(w)

    variants = DEFAULT_VARIANTS.get(w, [])
    if args.variants:
        variants = []
        for line in Path(args.variants).read_text(encoding="utf-8").splitlines():
            if not line.strip() or line.startswith("#"):
                continue
            f = line.split("\t")
            variants.append((f[0].strip(), f[1].strip(),
                             f[2].strip() if len(f) > 2 else ""))
    if not variants:
        print(f"no variant list for {w!r}; pass --variants FILE "
              "(label<TAB>SPR<TAB>note)")
        return 1

    sd = d / f"sweep_{w}"
    sd.mkdir(parents=True, exist_ok=True)

    # Substitute the SPR literal for the word, keeping everything else. The
    # engine reads `\![...]` itself; the FE dump exe does not, which is why the
    # control below is rendered from PLAIN text.
    dump = {"SPFY_ETAGS_DUMP": "1"}
    rendered = []
    for label, spr, note in variants:
        toks = text.split()
        for i, t in enumerate(toks):
            if norm(t) == w:
                # `--absorb N` folds the N words BEFORE the target into the
                # same escape. That exists because splitting the text at the
                # escape strands whatever word ends the plain run, and the FE
                # then applies utterance-final rules to it -- see the
                # perturbation control below, which is what found it.
                j = max(0, i - args.absorb)
                toks[j:i + 1] = ["\\![" + spr + "]"
                                 + re.sub(r"[A-Za-z0-9']", "", t)]
                break
        vt = " ".join(toks)
        wav = sd / f"{label}.wav"
        _m, err = render(vt, wav, env_extra=dump, word_events=False)
        if not wav.exists():
            print(f"  -- render failed for {label}: {err[-200:]}")
            continue
        level_match(wav)
        rendered.append({"label": label, "spr": spr, "note": note,
                         "text": vt, "wav": str(wav),
                         "tagged": tagged_words(err)})

    plain = sd / "_plain_text.wav"
    _m, perr = render(text, plain, env_extra=dump, word_events=False)
    level_match(plain)
    rendered.insert(0, {"label": "PLAIN(text)", "spr": "-",
                        "note": "no SPR at all -- the engine's own choice",
                        "text": text, "wav": str(plain),
                        "tagged": tagged_words(perr)})

    # CONTROL: an escape is supposed to change the pronunciation of ONE word.
    # Anything else it changes is the ROUTE talking, and it lands in the audio
    # alongside whatever the phonemes did, so the sweep cannot be read until
    # this is clean.
    pw = rendered[0]["tagged"]
    ti = next((i for i, t in enumerate(pw) if norm(t[0]) == w), len(pw) - 1)
    gone = set(range(max(0, ti - args.absorb), ti + 1))
    base_other = [t for i, t in enumerate(pw) if i not in gone]
    print("\nPERTURBATION CONTROL — what each escape changed BESIDES the "
          "target word:")
    for r in rendered[1:]:
        other = [t for t in r["tagged"] if t[1] != "undef"]
        diff = [(a, b) for a, b in zip(base_other, other) if a != b]
        extra = "" if len(base_other) == len(other) else \
            f"  ({len(base_other)} words before, {len(other)} after)"
        if not diff and not extra:
            print(f"  {r['label']:14s} clean")
        else:
            print(f"  {r['label']:14s} ⚠ {len(diff)} word(s) changed{extra}")
            for a, b in diff[:4]:
                print(f"        {a[0]}/{a[1]},{a[2]} [{a[3]}]")
                print(f"     -> {b[0]}/{b[1]},{b[2]} [{b[3]}]")

    refs = [r for r in man["rows"] if r["kind"] == "ref"]
    wavs = [r["wav"] for r in rendered] + [r["wav"] for r in refs]
    spans = align_all(wavs, words)

    def stats_for(path, bw=None):
        x = read_wav(path)
        sp = {a: (b, c) for a, b, c in spans.get(str(path), [])}
        if wi not in sp:
            return None
        f0, t1 = f0_praat(x)
        ref_hz = float(np.nanmedian(f0)) if np.any(~np.isnan(f0)) else None
        st = word_stats(x, sp[wi], f0, t1, ref_hz=ref_hz, f2=f2_track(x))
        if st:
            st["utt_ms"] = len(x) / SR * 1000.0
            # A row whose link cut below the formant cannot report it: the
            # tracker will still return a number and it will be an artefact.
            if bw and st.get("f2_max", 0.0) > 0.85 * bw:
                for k in ("f2_start", "f2_end", "f2_rise", "f2_max"):
                    st.pop(k, None)
                st["f2_dropped_bandwidth"] = bw
        return st

    ref_stats = [s for s in (stats_for(r["wav"],
                                       _f(r.get("cue", {}).get("bandwidth_hz")))
                             for r in refs) if s]
    nf2 = sum(1 for s in ref_stats if "f2_rise" in s)
    if nf2 < len(ref_stats):
        print(f"⚠ {len(ref_stats) - nf2} reference(s) dropped from the F2 "
              f"columns: their link cut below the formant, so any F2 read off "
              f"them would be the filter, not the voice")
    if len(ref_stats) < 2:
        print("fewer than 2 usable references -- there is no scale to read "
              "anything against; refusing to score")
        return 1

    keys = ("dur_ms", "closure_ms", "syl2_frac", "f2_start", "f2_rise",
            "f0_delta_st", "e_centroid")
    band = {}
    for k in keys:
        v = np.array([s[k] for s in ref_stats if k in s], dtype=float)
        if len(v) >= 2:
            band[k] = (float(np.median(v)), float(np.std(v, ddof=1)), len(v))
    keys = tuple(k for k in keys if k in band)

    sc = man.get("aligner_scatter_ms") or 0.0
    print(f"\nWORD “{w}”  —  {len(ref_stats)} off-air references, "
          f"{len(rendered)} renders")
    print("\nREFERENCE-TO-REFERENCE SCALE. This is the floor: a render that "
          "lands inside it is INDISTINGUISHABLE from the references, which is "
          "not the same as matching them.")
    for k in keys:
        m, s, nn = band[k]
        print(f"  {k:12s} median {m:8.2f}   ref-to-ref sd {s:7.2f}  (n={nn})")
    if sc:
        print(f"  ⚠ word boundaries carry {sc:.0f} ms of aligner scatter and "
              f"land on a ~20 ms frame grid, so a dur_ms or closure_ms "
              f"difference under ~{2 * sc:.0f} ms is noise")
    print("⚠ e_centroid is the least channel-robust of these (a band-limited "
          "link moves it). dur_ms, closure_ms and syl2_frac are timing and "
          "f0_delta_st is a ratio — none of those care about the channel.")

    hdr = f"{'variant':14s} {'SPR':12s}"
    for k in keys:
        hdr += f" {k[:9]:>9s} {'z':>6s}"
    print("\n" + hdr + f" {'|z|sum':>7s}")
    scored = []
    for r in rendered:
        st = stats_for(r["wav"])
        if not st:
            print(f"{r['label']:14s} {r['spr']:12s}   (alignment failed)")
            continue
        zs, line = [], f"{r['label']:14s} {r['spr']:12s}"
        for k in keys:
            m, s, _ = band[k]
            if k in st and s > 1e-9:
                z = (st[k] - m) / s
                zs.append(abs(z))
                line += f" {st[k]:9.2f} {z:+6.2f}"
            else:
                line += f" {st.get(k, float('nan')):9.2f} {'--':>6s}"
        tot = float(np.nansum(zs))
        scored.append((tot, r, st))
        print(line + f" {tot:7.2f}")

    scored.sort(key=lambda t: t[0])
    print("\nclosest to the off-air references, on channel-robust measures "
          "only:")
    for tot, r, _st in scored[:4]:
        print(f"  |z|sum {tot:5.2f}  {r['label']:14s} {r['spr']:12s} "
              f"{r['note']}")
    lim = 1.0 * len(keys)
    inside = [t for t in scored if t[0] <= lim]
    print(f"\n{len(inside)} of {len(scored)} variants sit inside "
          f"|z|sum<={lim:.0f} (~1 sd per measure) — this instrument does not "
          f"separate those from each other.")

    # POSITIVE CONTROL, and it is the whole point of including `fe_default`:
    # that variant spells the word EXACTLY as the FE already does, so if the
    # `\![...]` route were a neutral way to restate a pronunciation it would
    # render byte-identically to plain text. Any gap between them is the
    # ROUTE's own bias and it contaminates every other row in the table.
    by = {r["label"]: (r, st) for _t, r, st in scored}
    if "PLAIN(text)" in by and "fe_default" in by:
        p, (fr, f) = by["PLAIN(text)"][1], by["fe_default"]
        same = (Path(sd / "_plain_text.wav").read_bytes()
                == Path(sd / "fe_default.wav").read_bytes())
        print("\nCONTROL — the SPR route restating the FE's own spelling:")
        print(f"  plain text        dur {p['dur_ms']:6.1f} ms   closure "
              f"{p.get('closure_ms', float('nan')):6.1f}")
        print(f"  \\![{fr['spr']}]  dur {f['dur_ms']:6.1f} ms   closure "
              f"{f.get('closure_ms', float('nan')):6.1f}")
        print(f"  byte-identical: {same}")
        if not same:
            print(f"  ⚠ THE SPR ROUTE IS NOT NEUTRAL. Same phonemes, same "
                  f"stresses, {f['dur_ms'] - p['dur_ms']:+.0f} ms. Every SPR "
                  f"row above carries that offset on top of whatever its "
                  f"phonemes did, so the table ranks the ROUTE as much as the "
                  f"spelling. Read differences BETWEEN SPR rows, never SPR "
                  f"against plain.")

    # Which variants the engine could not tell apart at all.
    digest = {}
    for _t, r, _st in scored:
        digest.setdefault(Path(r["wav"]).read_bytes(), []).append(r["label"])
    dup = [v for v in digest.values() if len(v) > 1]
    if dup:
        print("\nBYTE-IDENTICAL renders — these spellings are the same input "
              "as far as the engine is concerned:")
        for g in dup:
            print("  " + " == ".join(g))

    (sd / "sweep.json").write_text(json.dumps(
        {"word": w, "band": band, "aligner_scatter_ms": sc,
         "identical_groups": dup,
         "variants": [{"label": r["label"], "spr": r["spr"], "note": r["note"],
                       "text": r["text"], "wav": r["wav"], "stats": st,
                       "zsum": tot} for tot, r, st in scored]},
        indent=1), encoding="utf-8")
    print(f"\nwrote {sd / 'sweep.json'}   ({len(rendered)} wavs in {sd})")
    return 0


# ------------------------------------------------------------------ cli ----
def cmd_search(args):
    hits = search(args.phrase, args.speaker)
    if not hits:
        print(f"no exact match for {args.phrase!r}")
        return 1
    usable = [h for h in hits if h["usable"]]
    years = sorted({h["year"] for h in usable})
    print(f"{len(hits)} exact matches · {len(usable)} usable · "
          f"years {years[0]}-{years[-1]} ({len(years)} distinct) · "
          f"{len({h['state'] for h in usable})} offices")
    print(f"\n{'id':>7s} {'office':12s} {'year':>5s} {'dur':>6s} {'snr':>6s} "
          f"{'bw':>6s} {'hum':>6s} {'f0':>6s} {'t':>2s} {'clean':>6s}  why-not")
    for h in hits[:args.top]:
        print(f"{h['id']:7d} {(h['state'] or '?')[:12]:12s} "
              f"{h['year'] or 0:5d} {_f(h['dur_ms'], 0):6.0f} "
              f"{_f(h['snr_db'], 0):6.1f} {_f(h['bandwidth_hz'], 0):6.0f} "
              f"{_f(h['hum_db'], 0):6.1f} {_f(h['f0_med'], 0):6.1f} "
              f"{(h['tier_listen'] or '-'):>2s} {h['clean']:6.3f}  "
              f"{'; '.join(h['junk'])}")
    print("\nwould pick (year-spread first):")
    for h in pick_spread(usable, args.n):
        print(f"  {h['id']:7d} {h['year']} {(h['state'] or '?')[:18]:18s} "
              f"clean {h['clean']:.3f}  {Path(h['audio_path']).name}")
    return 0


def main():
    # A Windows console is cp1252 and this tool's warnings carry "⚠" and "—";
    # without this the sweep DIES on its own caveat text.
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("search", help="grade corpus cues for a phrase")
    s.add_argument("--phrase", required=True)
    s.add_argument("--speaker", default="Tom")
    s.add_argument("--top", type=int, default=25)
    s.add_argument("--n", type=int, default=MAX_REFS)
    s.set_defaults(fn=cmd_search)

    b = sub.add_parser("build", help="pull refs + render ours + align")
    b.add_argument("--phrase", required=True)
    b.add_argument("--text", help="text to render (default: the phrase)")
    b.add_argument("--out", required=True)
    b.add_argument("--n", type=int, default=MAX_REFS)
    b.add_argument("--speaker", default="Tom")
    b.add_argument("--clean", action="store_true", help="wipe --out first")
    b.add_argument("--zoom-hint", help="print the FE's phonemes for this word")
    b.set_defaults(fn=build)

    p = sub.add_parser("plot", help="draw the stack")
    p.add_argument("--dir", required=True)
    p.add_argument("--view", choices=("wave", "spec", "both"), default="wave")
    p.add_argument("--align", choices=("none", "affine", "warp"),
                   default="affine")
    p.add_argument("--zoom", help="crop every row to this word")
    p.add_argument("--pad-ms", type=float, default=80.0)
    p.add_argument("--ours", help="use THIS wav as row 0 instead of the "
                                  "manifest's render (e.g. a sweep variant)")
    p.add_argument("--png")
    p.set_defaults(fn=plot)

    cv = sub.add_parser("coverage", help="can the voice SAY this word? "
                                         "(thin wrapper over inventory.py)")
    cv.add_argument("--word", required=True)
    cv.add_argument("--sentence", help="take the phones from the engine's own "
                                       "tagged dump for this sentence")
    cv.add_argument("--voices", nargs="+", default=["tom"])
    cv.add_argument("--context", type=int, default=6)
    cv.add_argument("--top", type=int, default=10)
    cv.add_argument("--force", action="store_true")
    cv.set_defaults(fn=coverage)

    rp = sub.add_parser("report", help="per-word durations and gaps, numeric")
    rp.add_argument("--dir", required=True)
    rp.add_argument("--ours", help="measure THIS wav as row 0 instead of the "
                                   "manifest's render — a sweep variant, or "
                                   "another engine")
    rp.set_defaults(fn=report)

    w = sub.add_parser("sweep", help="score SPR variants of one word")
    w.add_argument("--dir", required=True)
    w.add_argument("--word", required=True)
    w.add_argument("--variants", help="label<TAB>SPR<TAB>note per line")
    w.add_argument("--absorb", type=int, default=0,
                   help="also replace this many words BEFORE the target, so "
                        "the escape does not strand a function word at the "
                        "end of the preceding plain run (the SPR literal must "
                        "then spell those words too)")
    w.set_defaults(fn=sweep)

    a = ap.parse_args()
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
