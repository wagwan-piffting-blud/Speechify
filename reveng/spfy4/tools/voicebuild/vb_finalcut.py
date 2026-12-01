#!/usr/bin/env python3
"""Did the aligner CUT her phrase-final fricatives, or are they really short?

`vb_finallen.py` says phrase-final /Z/ runs x0.55 of medial /Z/ in her corpus
while phrase-final /R/ runs x2.58. Final lengthening is one of the most robust
effects in speech, so a final sibilant coming out 45% SHORTER than a medial one
is a claim about the aligner, not about her -- but the aligner cannot be used
to check the aligner. This escapes that circularity the way
`project_acoustaudit_confirms_not_discovers` did: with the audio itself.

For every phrase-final phone, measure high-band RMS (frication lives at
2-4 kHz in 8 kHz audio) in three windows:

    inside   the last 20 ms before the aligner's boundary
    after    20-60 ms past it, which the aligner called silence
    floor    deep inside a long silence in the same recording

TRUNCATED  after >> floor and close to inside -- the sound continues past the
           boundary and the build is cutting it off
CORRECT    after ~= floor -- the aligner stopped where the sound stopped

⚠ A CONTROL THAT CAN FAIL. Phrase-final sonorants (R N M L), which the aligner
already reports as LONG, must come out CORRECT. If everything reads as
truncated, the measurement is broken, not the corpus.

    py vb_finalcut.py
"""
import argparse
import os
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from vb_finallen import tiers                # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

OBSTRUENT = {"Z", "S", "SH", "ZH", "CH", "JH", "F", "V", "TH", "DH",
             "P", "T", "K", "B", "D", "G"}
SONORANT = {"R", "N", "M", "L", "NG", "W", "Y"}
VOWEL = {"AA", "AE", "AH", "AO", "AW", "AY", "EH", "ER", "EY", "IH", "IY",
         "OW", "OY", "UH", "UW"}
MEASURED = OBSTRUENT | SONORANT | VOWEL
AUDIO = Path(r"/home/wags/Documents/Speechify/reveng/en-US/donnast2"
             r"/output/audio")


def hi_rms(x, sr):
    """RMS above 2 kHz, via a one-pole difference (cheap, no scipy)."""
    if x.size < 8:
        return 0.0
    d = np.diff(x.astype(np.float64))      # +6 dB/oct: emphasises frication
    return float(np.sqrt(np.mean(d * d)))


def silence_floor(x, sr, words, minsil=0.10):
    """The recording's own quiet level, from the aligner's silent intervals.

    ⚠ TWO WAYS TO GET THIS WRONG, both found the hard way:
      - "middle of the longest pause > 300 ms" skips 895 of her 1348
        recordings, which the tool reports as `nosil` and passes through
        untouched. Looks like a clean run, misses two thirds of the corpus.
      - "5th percentile of all frames" covers everything and destroys the
        discrimination: on a cleanly-gated recording it lands on digital
        silence, the ratio goes to 1e9, and final sonorants stop reading as
        silent. Hence the absolute clamp against the recording's own level.
    """
    vals = []
    for a, b, txt in words:
        if txt.strip() or b - a < minsil:
            continue
        m0, m1 = a + 0.2 * (b - a), b - 0.2 * (b - a)
        seg = x[int(m0 * sr):int(m1 * sr)]
        if seg.size > 16:
            vals.append(hi_rms(seg, sr))
    overall = hi_rms(x, sr)
    if not vals:
        return max(0.02 * overall, 1e-9)
    return max(float(np.median(vals)), 1e-4 * overall, 1e-9)


def one(tg_path):
    import soundfile as sf
    stem = Path(tg_path).stem
    wav = AUDIO / f"{stem}.wav"
    if not wav.is_file():
        return []
    t = tiers(tg_path)
    words, phones = t.get("words") or [], t.get("phones") or []
    if not words or not phones:
        return []
    x, sr = sf.read(str(wav), dtype="float64", always_2d=False)
    if x.ndim > 1:
        x = x.mean(axis=1)

    floor = silence_floor(x, sr, words)

    ends = set()
    for i, (_a, bb, txt) in enumerate(words):
        if not txt.strip():
            continue
        nxt = words[i + 1] if i + 1 < len(words) else None
        if nxt is None or not nxt[2].strip():
            ends.add(round(bb, 6))

    out = []
    for pa, pb, ph in phones:
        ph = ph.strip()
        if not ph or ph in ("sil", "sp", "spn"):
            continue
        base = "".join(c for c in ph if not c.isdigit())
        if base not in MEASURED:
            continue
        fin = round(pb, 6) in ends
        i0, i1 = int((pb - 0.020) * sr), int(pb * sr)
        j0, j1 = int((pb + 0.020) * sr), int((pb + 0.060) * sr)
        if i0 < 0 or j1 > x.size or i1 <= i0 or j1 <= j0:
            continue
        out.append((base, fin, hi_rms(x[i0:i1], sr), hi_rms(x[j0:j1], sr),
                    floor, (pb - pa) * 1000.0))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tg", default=r"/home/wags/ctmp/donnast2_tg8_arpacanon_flat")
    ap.add_argument("--workers", type=int, default=min(24, os.cpu_count() or 8))
    a = ap.parse_args()

    files = sorted(Path(a.tg).glob("*.TextGrid"))
    rows = []
    with ProcessPoolExecutor(max_workers=a.workers) as ex:
        for r in ex.map(one, [str(x) for x in files], chunksize=16):
            rows.extend(r)
    print(f"{len(rows):,} phone boundaries measured from {len(files)} "
          f"recordings\n")

    def tab(sel, label):
        s = [r for r in rows if sel(r)]
        if len(s) < 20:
            return
        ins = np.array([r[2] / max(r[4], 1e-12) for r in s])
        aft = np.array([r[3] / max(r[4], 1e-12) for r in s])
        print(f"  {label:<28s} n={len(s):<6d} inside {np.median(ins):>7.1f}x  "
              f"after {np.median(aft):>7.1f}x  "
              f"after/inside {np.median(aft)/max(np.median(ins),1e-9):>5.2f}")

    print("high-band RMS as a multiple of the recording's own silence floor")
    tab(lambda r: r[1] and r[0] in OBSTRUENT, "FINAL obstruent")
    tab(lambda r: (not r[1]) and r[0] in OBSTRUENT, "medial obstruent")
    tab(lambda r: r[1] and r[0] in SONORANT, "FINAL sonorant  [control]")
    tab(lambda r: (not r[1]) and r[0] in SONORANT, "medial sonorant [control]")
    tab(lambda r: r[1] and r[0] in VOWEL, "FINAL vowel")
    tab(lambda r: (not r[1]) and r[0] in VOWEL, "medial vowel")
    print()
    for ph in ("Z", "S", "T", "K", "R", "N", "M", "L",
               "IY", "IH", "AH", "ER", "OW", "EY"):
        tab(lambda r, p=ph: r[1] and r[0] == p, f"FINAL {ph}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
