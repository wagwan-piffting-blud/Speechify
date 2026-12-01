#!/usr/bin/env python3
"""Lay out an MFA corpus for Donna, decoded at the rate the MODEL wants.

Three things this fixes about handing MFA `output/audio` directly.

⛔ ALIGN AT 8 kHz. MEASURED, AND IT IS THE OPPOSITE OF THE OBVIOUS ANSWER.
`vb_donna_assemble` decodes her CRS mp3s with `-ar 8000` because the VDB is
8 kHz u-law. Her source mp3s are 16 kHz mono and `english_us_arpa` is a 16 kHz
model, so the reasonable expectation is that aligning the 8 kHz derivative
throws away the 4-8 kHz band where /s/ /sh/ /f/ /th/ live. Both arms were run
-- same dictionary, same model, same transcripts, same crops, so every
utterance is its own control -- and 8 kHz won:

    speech_log_likelihood     8 kHz better on 294 of 300   p = 1e-78
    overall_log_likelihood    8 kHz better on 238 of 300   p = 2e-25
    phone_duration_deviation  a tie, 142 vs 158            p = 0.39
    utterances aligned        8 kHz 302,  16 kHz 300

Two `buf_` files align at 8 kHz and fail at 16 kHz. The band is there in the
container but the source is a 24 kbps mp3 of telephony-grade broadcast audio,
so what fills 4-8 kHz is codec structure the acoustic model never saw in
training. MFA's own SNR estimate does NOT flag it (16 kHz is marginally
higher), which is why this had to be run rather than argued.

The rate is still a flag: the finding is about THIS corpus, and a voice built
from clean wideband recordings should be re-measured, not assumed.

⭐ 10 OF 304 BUILD WAVS ARE CROPS, AND THE CROP IS RIGHT. A fresh decode of
`cle_20130316121524_CLECLINW4` runs 74.3 s where the build wav runs 12.6 s.
Measured against the 294 recordings whose durations agree -- 8.35-11.55
phones/s at p05-p95 -- every one of the 10 transcripts fits the CROPPED
duration and none fits the full mp3, so the extra audio is material the text
does not cover. Taking the whole mp3 would hand the aligner minutes of speech
with no transcript and it would smear the labels across all of it.

So the crop is LOCATED rather than guessed: decode at 8 kHz too, find the
build wav inside it by normalised cross-correlation, and cut the same span out
of the high-rate decode. A crop that does not correlate is reported, not
silently used.

⚠ MFA TREATS `.txt` AS A TRANSCRIPT TOO. `output/audio` holds `.wav` `.lab`
`.txt` and `.fe` per stem, and the `.txt` is the RAW text -- "51", "mph",
"29.85" -- which is not what she says and is not in the dictionary. Two
transcripts for one wav is a corpus MFA either rejects or resolves the wrong
way, so the corpus is laid out fresh with wav+lab only.

    python vb_mfacorpus.py                       # 8 kHz, the measured winner
    python vb_mfacorpus.py --rate 16000 --out /home/wags/ctmp/donna_mfa16
"""
import argparse
import os
import subprocess
import sys
import tempfile
import wave
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))

from paths import BY_SPEAKER, REPO  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

DEF_LAB = REPO / "reveng" / "en-US" / "donnart" / "output" / "audio"
DEF_SRC = Path(BY_SPEAKER) / "donna"
DEF_OUT = Path(r"/home/wags/ctmp/donna_mfa")

# A decode that differs in length from the build corpus by more than this is
# a crop to be located, not encoder-delay jitter to be ignored.
MAX_DUR_DRIFT_MS = 5.0
# Both signals are the same decoder's output from the same mp3, so a correct
# offset correlates essentially perfectly. Anything below this is not the
# same audio and must not be passed off as the crop.
MIN_CORR = 0.98


def read_wav(p):
    with wave.open(str(p)) as w:
        if w.getsampwidth() != 2 or w.getnchannels() != 1:
            raise ValueError(f"{p}: expected mono s16")
        n, sr = w.getnframes(), w.getframerate()
        x = np.frombuffer(w.readframes(n), dtype="<i2").astype(np.float64)
    return x, sr


def dur_ms(p):
    with wave.open(str(p)) as w:
        return 1000.0 * w.getnframes() / float(w.getframerate())


def locate(hay, needle):
    """Best (offset, r) for `needle` inside `hay`, normalised correlation.

    Numerator by FFT; the sliding window energy comes from a cumulative sum,
    so this is O(n log n) rather than the O(n*m) a direct scan would cost --
    140 s against 12 s at 8 kHz is 1.1e6 by 1.0e5 samples.
    """
    n, m = hay.size, needle.size
    if m > n:
        return 0, 0.0
    hay = hay - hay.mean()
    needle = needle - needle.mean()
    ny = float(np.sqrt(needle @ needle))
    if ny == 0.0:
        return 0, 0.0
    size = 1 << int(np.ceil(np.log2(n + m)))
    num = np.fft.irfft(np.fft.rfft(hay, size)
                       * np.conj(np.fft.rfft(needle, size)),
                       size)[:n - m + 1]
    cs = np.concatenate(([0.0], np.cumsum(hay * hay)))
    den = np.sqrt(np.maximum(cs[m:n + 1] - cs[:n - m + 1], 1e-12)) * ny
    r = num / den
    k = int(np.argmax(r))
    return k, float(r[k])


def ffmpeg_decode(src, dst, rate):
    r = subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(src),
         "-ac", "1", "-ar", str(rate), "-sample_fmt", "s16", str(dst)],
        capture_output=True, text=True)
    return r.returncode == 0 and Path(dst).is_file(), r.stderr.strip()[:160]


def write_wav(p, x, rate):
    with wave.open(str(p), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(np.clip(x, -32768, 32767).astype("<i2").tobytes())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=str(DEF_SRC),
                    help="directory of source mp3s")
    ap.add_argument("--labs", default=str(DEF_LAB),
                    help="directory holding <stem>.lab and the 8 kHz build "
                         "wavs that define which span is transcribed")
    ap.add_argument("--out", default=str(DEF_OUT))
    ap.add_argument("--rate", type=int, default=8000,
                    help="8000 is the measured winner for this corpus; see "
                         "the module docstring before raising it")
    ap.add_argument("--speaker", default="donna",
                    help="MFA speaker directory name; one speaker throughout")
    ap.add_argument("--workers", type=int,
                    default=min(24, os.cpu_count() or 4))
    a = ap.parse_args()

    src, labd = Path(a.src), Path(a.labs)
    out = Path(a.out) / a.speaker
    out.mkdir(parents=True, exist_ok=True)

    labs = sorted(labd.glob("*.lab"))
    if not labs:
        print(f"no .lab files in {labd}", file=sys.stderr)
        return 1
    jobs, missing = [], []
    for p in labs:
        m = src / f"{p.stem}.mp3"
        (jobs if m.is_file() else missing).append(
            (p, m) if m.is_file() else p.stem)
    print(f"{len(labs):,} labels, {len(jobs):,} with a source mp3"
          + (f", {len(missing)} WITHOUT" if missing else ""))
    if missing:
        print(f"  ⚠ {missing[:6]}")

    scratch = Path(tempfile.mkdtemp(prefix="vb_mfacorpus_"))

    def one(job):
        lab, mp3 = job
        stem = lab.stem
        ref = labd / f"{stem}.wav"
        dst = out / f"{stem}.wav"
        ok, err = ffmpeg_decode(mp3, dst, a.rate)
        if not ok:
            return stem, "decode-failed", err, None
        (out / f"{stem}.lab").write_text(
            lab.read_text(encoding="utf-8", errors="replace").strip(),
            encoding="utf-8")
        if not ref.is_file():
            return stem, "no-reference", "", None
        drift = dur_ms(dst) - dur_ms(ref)
        if abs(drift) <= MAX_DUR_DRIFT_MS:
            return stem, "whole", "", None

        # Cropped. Find where the transcribed span sits, at the REFERENCE
        # rate so the two signals are directly comparable, then cut the same
        # span out of the high-rate decode.
        tmp8 = scratch / f"{stem}.8k.wav"
        ok, err = ffmpeg_decode(mp3, tmp8, 8000)
        if not ok:
            return stem, "decode8-failed", err, None
        hay, sr8 = read_wav(tmp8)
        needle, srn = read_wav(ref)
        if srn != sr8:
            return stem, "rate-mismatch", f"{srn} vs {sr8}", None
        k, r = locate(hay, needle)
        t0 = k / float(sr8)
        span = needle.size / float(sr8)
        if r < MIN_CORR:
            return stem, "no-match", f"r={r:.3f} at {t0:.2f}s", (t0, span, r)
        hi, srh = read_wav(dst)
        i0 = int(round(t0 * srh))
        i1 = min(i0 + int(round(span * srh)), hi.size)
        write_wav(dst, hi[i0:i1], srh)
        tmp8.unlink(missing_ok=True)
        return stem, "cropped", "", (t0, span, r)

    tally, detail, failed = {}, [], []
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        for f in as_completed([ex.submit(one, j) for j in jobs]):
            stem, kind, err, loc = f.result()
            tally[kind] = tally.get(kind, 0) + 1
            if kind == "cropped":
                detail.append((stem, loc))
            elif kind != "whole":
                failed.append((stem, kind, err, loc))

    print(f"\n  decoded at {a.rate:,} Hz -> {out}")
    for k in sorted(tally):
        print(f"    {k:<16s} {tally[k]:>4d}")
    if detail:
        print("\n  crops located inside the full mp3:")
        for stem, (t0, span, r) in sorted(detail):
            print(f"    {stem:<32s} {t0:8.2f}s + {span:6.2f}s   r={r:.4f}")
    if failed:
        print("\n  ⛔ not usable:")
        for stem, kind, err, loc in sorted(failed):
            print(f"    {stem:<32s} {kind}  {err}")

    # Everything above is per file. This is the corpus-level question: does
    # every wav now match the length the transcript was verified against?
    bad = []
    for lab in labs:
        w, r = out / f"{lab.stem}.wav", labd / f"{lab.stem}.wav"
        if not w.is_file():
            bad.append((lab.stem, "missing"))
        elif r.is_file() and abs(dur_ms(w) - dur_ms(r)) > MAX_DUR_DRIFT_MS:
            bad.append((lab.stem, f"{dur_ms(w)-dur_ms(r):+.0f} ms"))
    print(f"\n  duration vs the build corpus: "
          f"{'all %d within %.0f ms   ok' % (len(labs), MAX_DUR_DRIFT_MS)}"
          if not bad else f"\n  ⛔ {len(bad)} differ: {bad[:8]}")
    n_wav = len(list(out.glob("*.wav")))
    n_lab = len(list(out.glob("*.lab")))
    stray = sorted({p.suffix for p in out.iterdir()} - {".wav", ".lab"})
    print(f"  corpus: {n_wav:,} wav / {n_lab:,} lab"
          + (f"   ⛔ stray extensions {stray}" if stray else "   no stray files"))
    return 1 if (failed or bad or n_wav != n_lab) else 0


if __name__ == "__main__":
    sys.exit(main())
