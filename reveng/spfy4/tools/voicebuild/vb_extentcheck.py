#!/usr/bin/env python3
"""Does the transcript cover the whole recording, or only part of it?

MFA force-aligns whatever text it is given across whatever audio it is given.
Hand it the text of ONE product and a file containing FOUR, and it returns a
complete, confident, internally consistent alignment -- of the right words onto
the wrong audio. Nothing downstream can detect that: the units tile, the
boundaries look clean, the phone set is legal, and the audio it never reached
simply produces no units, so "un-modelled audio" reads zero.

The signature is SPEECH OUTSIDE THE ALIGNED EXTENT. A transcript that matches
its recording leaves only silence and the CRS tones outside the tier; one that
covers a quarter of the file leaves minutes of speech there.

    speech_out   seconds of speech before the first / after the last tier word
    cover        speech inside the tier extent / all speech in the file

⚠ THE CONTROL IS THE OTHER ARM, NOT A THRESHOLD. `cover` is meaningless without
knowing what a KNOWN-GOOD pairing scores through this same detector -- lead-in
tones, trailing silence and the detector's own floor all cost coverage. Read the
distribution, not any single number. `--floor` prints what a deliberately
truncated transcript scores, so the metric is known to be able to fail.

    python vb_extentcheck.py                 screen every recording
    python vb_extentcheck.py --locate STEM   where the .lab text ACTUALLY sits
"""
import argparse
import json
import os
import re
import sys
import wave
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import DATA, REPO  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

OUT = REPO / "reveng" / "en-US" / "donnart" / "output"
AUDIO = OUT / "audio"
TG = OUT / "audio_tg"
WHISPER = DATA / "wayback_whisper"
REPORT = DATA / "vb_extent.json"

_IVAL = re.compile(r"intervals \[\d+\]:\s*xmin = ([\d.]+)\s*xmax = ([\d.]+)\s*"
                   r'text = "([^"]*)"')
_W = re.compile(r"[a-z']+")

FRAME_MS = 25


def word_tier(path):
    txt = path.read_text(encoding="utf-8", errors="replace")
    cut = txt.find('name = "words"')
    if cut < 0:
        return []
    end = txt.find('name = "phones"', cut)
    seg = txt[cut:end if end > 0 else len(txt)]
    return [(float(a), float(b), w)
            for a, b, w in _IVAL.findall(seg) if w.strip()]


def speech_mask(wav_path):
    """Per-frame speech/not, and the frame duration.

    Deliberately crude and threshold-free-ish: the level that separates speech
    from an off-air noise floor varies by decades and by office, so the floor is
    taken PER FILE from its own quiet frames rather than fixed.
    """
    with wave.open(str(wav_path), "rb") as w:
        sr, n = w.getframerate(), w.getnframes()
        pcm = np.frombuffer(w.readframes(n), dtype="<i2").astype(np.float32)
    if pcm.size == 0:
        return np.zeros(0, bool), 0.0, 0.0
    fl = max(1, int(sr * FRAME_MS / 1000))
    nf = pcm.size // fl
    if nf == 0:
        return np.zeros(0, bool), fl / sr, pcm.size / sr
    fr = pcm[:nf * fl].reshape(nf, fl)
    rms = np.sqrt((fr * fr).mean(axis=1) + 1e-9)
    db = 20.0 * np.log10(rms + 1e-9)
    floor = np.percentile(db, 10)
    peak = np.percentile(db, 95)
    # 25 dB below the loud frames, but never inside the noise floor itself.
    thr = max(peak - 25.0, floor + 6.0)
    return db > thr, fl / sr, pcm.size / sr


def screen(stems, trunc=0.0):
    rows = []
    for stem in stems:
        wav = AUDIO / f"{stem}.wav"
        tgp = TG / f"{stem}.TextGrid"
        if not (wav.is_file() and tgp.is_file()):
            continue
        tier = word_tier(tgp)
        if not tier:
            continue
        mask, fdur, dur = speech_mask(wav)
        if mask.size == 0:
            continue
        t0, t1 = tier[0][0], tier[-1][1]
        if trunc:
            # FLOOR ARM: pretend the tier stopped early, which is exactly what
            # a transcript covering only the head of the file produces.
            t1 = t0 + (t1 - t0) * (1.0 - trunc)
        i0 = min(mask.size, max(0, int(t0 / fdur)))
        i1 = min(mask.size, max(0, int(t1 / fdur)))
        tot = float(mask.sum()) * fdur
        inside = float(mask[i0:i1].sum()) * fdur
        rows.append({
            "stem": stem,
            "wav_s": round(dur, 2),
            "tier_s": round(t1 - t0, 2),
            "speech_s": round(tot, 2),
            "in_s": round(inside, 2),
            "out_s": round(tot - inside, 2),
            "pre_s": round(float(mask[:i0].sum()) * fdur, 2),
            "post_s": round(float(mask[i1:].sum()) * fdur, 2),
            "cover": round(inside / tot, 4) if tot > 0 else 0.0,
        })
    return rows


# ---------------------------------------------------------------- locate ----

# The two sides spell almost nothing the same way: the .lab holds the front
# end's realization ("wun", "doubleyou", "inches" for `in`) and Whisper writes
# ordinary prose with digits. Matching on long alphabetic words only sidesteps
# every one of those differences without needing a normalizer to be right.
def content(tokens):
    return [w for w in tokens if len(w) >= 4 and w not in _STOP]


_STOP = {"with", "then", "than", "that", "this", "from", "into", "wun",
         "inches", "doubleyou", "dollar", "there", "have", "will", "been",
         "less", "feet", "foot", "knot", "knots", "wind", "winds"}


# stem -> (start, end) of the vb_recrop window, in ORIGINAL file time. The
# Whisper cache is keyed to the original file, so a cropped recording has to be
# compared against the corresponding slice of it.
#
# ⚠ SHIFTING IS NOT ENOUGH -- THE CUT WORDS MUST BE REMOVED. Leaving them in at
# negative times let the matcher anchor .lab words to audio that no longer
# exists, and every cropped file's spread came back unchanged to three
# significant figures. That reads as "the crop achieved nothing" when what
# actually happened is the ruler still had the old audio on it.
CROP = {}


def whisper_words(office, ts, pil, span=None):
    p = WHISPER / office / f"{ts}_{pil}.json"
    if not p.is_file():
        return None, p
    d = json.loads(p.read_text(encoding="utf-8"))
    lo, hi = span if span else (0.0, float("inf"))
    out = []
    for s in d.get("segments", []):
        ws = _W.findall(s.get("text", "").lower())
        if not ws:
            continue
        a, b = float(s["start"]), float(s["end"])
        step = (b - a) / len(ws)
        for k, w in enumerate(ws):
            t = a + k * step
            if lo <= t <= hi:
                out.append((w, t - lo))
    return out, p


def locate(stem):
    office, ts, pil = stem.split("_", 2)
    ww, wp = whisper_words(office, ts, pil)
    if ww is None:
        print(f"  no whisper cache at {wp}")
        return None
    lab = _W.findall((AUDIO / f"{stem}.lab")
                     .read_text(encoding="utf-8", errors="replace").lower())
    tier = word_tier(TG / f"{stem}.TextGrid")
    a = content(lab)
    b_words = [w for w, _ in ww]
    b_times = [t for _, t in ww]
    keep = [i for i, w in enumerate(b_words) if len(w) >= 4 and w not in _STOP]
    b = [b_words[i] for i in keep]
    if not a or not b:
        return None
    sm = SequenceMatcher(a=a, b=b, autojunk=False)
    blocks = [x for x in sm.get_matching_blocks() if x.size >= 4]
    if not blocks:
        print("  no matching block >= 4 content words")
        return None
    lo = min(x.b for x in blocks)
    hi = max(x.b + x.size for x in blocks) - 1
    matched = sum(x.size for x in blocks)
    t_lo = b_times[keep[lo]]
    t_hi = b_times[keep[min(hi, len(keep) - 1)]]
    return {"stem": stem,
            "lab_content": len(a), "matched": matched,
            "asr_span": (round(t_lo, 1), round(t_hi, 1)),
            "tier_span": (round(tier[0][0], 1), round(tier[-1][1], 1))}


# ----------------------------------------------------------------- drift ----

def drift_one(stem, shift=0.0, alt=None):
    """How far is each tier word from where the ASR heard that word?

    ⚠ COVERAGE 1.000 DOES NOT MEAN ALIGNED. If the transcript is the right
    LENGTH but the wrong CONTENT in the middle -- a dropped sentence, a repeated
    block -- MFA stretches the neighbours to fill and leaves a tier that starts
    and ends in exactly the right place with everything between it displaced.
    That file scores a perfect coverage and a ruined segmentation.

    The ruler is the cached Whisper pass over the SAME audio. Word times are
    interpolated inside each segment, so this resolves seconds, not
    milliseconds -- which is the right resolution for the failure being hunted
    (products displaced by tens of seconds) and useless for boundary work.
    """
    office, ts, pil = stem.split("_", 2)
    ww, _ = whisper_words(office if alt is None else alt[0],
                          ts if alt is None else alt[1],
                          pil if alt is None else alt[2],
                          None if alt is not None else CROP.get(stem))
    if not ww:
        return None
    lab = _W.findall((AUDIO / f"{stem}.lab")
                     .read_text(encoding="utf-8", errors="replace").lower())
    tier = word_tier(TG / f"{stem}.TextGrid")
    if len(tier) != len(lab):
        return {"stem": stem, "desync": True, "n": 0}
    ai = [i for i, w in enumerate(lab) if len(w) >= 4 and w not in _STOP]
    bi = [i for i, (w, _) in enumerate(ww) if len(w) >= 4 and w not in _STOP]
    a = [lab[i] for i in ai]
    b = [ww[i][0] for i in bi]
    if len(a) < 6 or len(b) < 6:
        return None
    sm = SequenceMatcher(a=a, b=b, autojunk=False)
    d = []
    for blk in sm.get_matching_blocks():
        for k in range(blk.size):
            t_tier = tier[ai[blk.a + k]][0]
            t_asr = ww[bi[blk.b + k]][1] + shift
            d.append(t_tier - t_asr)
    if len(d) < 6:
        return {"stem": stem, "n": len(d), "matched_frac": len(d) / len(a)}
    d = np.array(d)
    med = float(np.median(d))
    return {"stem": stem, "n": len(d), "matched_frac": round(len(d) / len(a), 3),
            "median_dt": round(med, 2),
            "spread_s": round(float(np.percentile(np.abs(d - med), 90)), 2),
            "max_dt": round(float(np.abs(d - med).max()), 2)}


def residuals(stem):
    """[(tier_time, tier_time - asr_time, word)] for every anchor word.

    A whole-file offset condemns the file; a spread does not, because the head
    can be placed correctly and only the tail drift. Ten `mph` decisions in one
    recording are worth keeping or discarding INDIVIDUALLY, and that needs the
    residual as a function of time rather than one number for the file.
    """
    office, ts, pil = stem.split("_", 2)
    ww, _ = whisper_words(office, ts, pil, CROP.get(stem))
    lp, tp = AUDIO / f"{stem}.lab", TG / f"{stem}.TextGrid"
    if not ww or not (lp.is_file() and tp.is_file()):
        return []
    lab = _W.findall(lp.read_text(encoding="utf-8", errors="replace").lower())
    tier = word_tier(tp)
    if len(tier) != len(lab):
        return []
    ai = [i for i, w in enumerate(lab) if len(w) >= 4 and w not in _STOP]
    bi = [i for i, (w, _) in enumerate(ww) if len(w) >= 4 and w not in _STOP]
    sm = SequenceMatcher(a=[lab[i] for i in ai], b=[ww[i][0] for i in bi],
                         autojunk=False)
    pts = []
    for blk in sm.get_matching_blocks():
        for k in range(blk.size):
            t = tier[ai[blk.a + k]][0]
            pts.append((t, t - ww[bi[blk.b + k]][1], lab[ai[blk.a + k]]))
    return sorted(pts)


def local_residual(pts, t, k=5):
    """Median residual and spread of the k anchors nearest time `t`.

    ⚠ NEVER JUDGE ON ONE ANCHOR. CRS bulletins repeat "south ... gusting ...
    degrees" once per city, so SequenceMatcher can pair the k-th occurrence with
    the wrong one and invent a single-point excursion between two clean
    neighbours. The median of five survives that; a sustained ramp does not.
    """
    if not pts:
        return None, None
    near = sorted(pts, key=lambda p: abs(p[0] - t))[:k]
    d = sorted(x[1] for x in near)
    return d[len(d) // 2], d[-1] - d[0]


def profile(stem):
    pts = residuals(stem)
    if not pts:
        print(f"  {stem}: no anchors (missing cache, or tier/lab desync)")
        return
    print(f"{stem}   {len(pts)} anchor words")
    print(f"{'tier t':>8s} {'residual':>9s}  word")
    for t, d, w in pts:
        bar = "#" * min(60, int(abs(d) * 4))
        print(f"{t:8.2f} {d:+9.2f}  {w:<16s} {bar}")


def drift(stems, worst):
    rows, null = [], []
    prev = None
    for stem in stems:
        r = drift_one(stem)
        if r:
            rows.append(r)
        # NULL ARM: the same .lab against the PREVIOUS recording's ASR. Weather
        # boilerplate still matches plenty of content words, so this is a real
        # null and not a trivially empty one.
        if prev is not None:
            n = drift_one(stem, alt=prev.split("_", 2))
            if n and "spread_s" in n:
                null.append(n)
        prev = stem
    ok = [r for r in rows if "spread_s" in r]
    de = [r for r in rows if r.get("desync")]
    sp = np.array([r["spread_s"] for r in ok])
    nsp = np.array([r["spread_s"] for r in null]) if null else np.array([0.0])
    print(f"{len(ok)} recordings measured, {len(de)} tier/lab DESYNC, "
          f"{len(rows) - len(ok) - len(de)} too few matches\n")
    print("SPREAD = p90 of |tier time - ASR time - median|, per recording")
    print(f"  measured  median {np.median(sp):.2f}s   p90 {np.percentile(sp, 90):.2f}s"
          f"   max {sp.max():.2f}s")
    print(f"  NULL arm  median {np.median(nsp):.2f}s   "
          f"(same .lab vs a DIFFERENT recording's ASR, n={len(null)})")
    for thr in (2.0, 5.0, 10.0):
        n = int((sp > thr).sum())
        print(f"  above {thr:4.1f}s: {n:3d} recordings ({n / len(ok):.1%})")
    # ⚠ SPREAD MISSES THE WORST FAILURE. A tier laid over a DIFFERENT product
    # in the same file is internally consistent -- NYCCWFNYC spreads 1.95s,
    # better than a third of the corpus -- and betrays itself only in the
    # OFFSET: every word 167s earlier than the ASR heard it. Rank on both.
    off = np.abs([r["median_dt"] for r in ok])
    noff = (np.abs([r["median_dt"] for r in null]) if null
            else np.array([0.0]))
    print("\nOFFSET = |median(tier time - ASR time)|, per recording")
    print(f"  measured  median {np.median(off):.2f}s   "
          f"p90 {np.percentile(off, 90):.2f}s   max {off.max():.2f}s")
    print(f"  NULL arm  median {np.median(noff):.2f}s")
    for thr in (3.0, 10.0, 30.0):
        n = int((off > thr).sum())
        print(f"  above {thr:4.1f}s: {n:3d} recordings ({n / len(ok):.1%})")

    print(f"\nworst {worst} by max(spread, |offset|):")
    print(f"{'stem':<40s} {'n':>4s} {'match':>6s} {'offset':>8s} "
          f"{'spread':>7s} {'max':>7s}")
    for r in sorted(ok, key=lambda x: -max(x["spread_s"],
                                           abs(x["median_dt"])))[:worst]:
        print(f"{r['stem']:<40s} {r['n']:4d} {r['matched_frac']:6.2f} "
              f"{r['median_dt']:8.2f} {r['spread_s']:7.2f} {r['max_dt']:7.2f}")
    if de:
        print(f"\ntier/lab token count DESYNC ({len(de)}):")
        for r in de:
            print(f"  {r['stem']}")
    return rows, null


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--locate", nargs="*", default=None)
    ap.add_argument("--drift", action="store_true")
    ap.add_argument("--profile", default=None,
                    help="residual vs time inside ONE recording")
    ap.add_argument("--floor", type=float, default=0.30,
                    help="truncate the tier by this fraction for the floor arm")
    ap.add_argument("--worst", type=int, default=40)
    ap.add_argument("--audio-dir", default=None)
    ap.add_argument("--tg-dir", default=None)
    ap.add_argument("--crop-map", default=None,
                    help="vb_recrop.json, so a cropped file is measured "
                         "against the right part of the Whisper cache")
    a = ap.parse_args()

    global AUDIO, TG          # noqa: PLW0603 -- deliberate: alternate corpora
    if a.audio_dir:
        AUDIO = Path(a.audio_dir)
    if a.tg_dir:
        TG = Path(a.tg_dir)
    if a.crop_map:
        CROP.update({k: (v["start"], v["end"]) for k, v in json.loads(
            Path(a.crop_map).read_text(encoding="utf-8"))["crops"].items()})

    if a.profile:
        profile(a.profile)
        return 0

    if a.drift:
        stems = sorted(p.stem for p in TG.glob("*.TextGrid")
                       if not p.stem.startswith("rvc_"))
        rows, null = drift(stems, a.worst)
        p = DATA / "vb_drift.json"
        p.write_text(json.dumps({"rows": rows, "null": null}, indent=1),
                     encoding="utf-8")
        print(f"\n-> {p}")
        return 0

    stems = sorted(p.stem for p in TG.glob("*.TextGrid")
                   if not p.stem.startswith("rvc_"))

    if a.locate is not None:
        targets = a.locate or [r["stem"] for r in json.loads(
            REPORT.read_text(encoding="utf-8"))["rows"] if r["cover"] < 0.9]
        print(f"locating {len(targets)} recording(s) in their own audio\n")
        print(f"{'stem':<40s} {'lab words':>9s} {'matched':>8s} "
              f"{'ASR says text is at':>22s}  {'tier put it at':>18s}")
        for stem in targets:
            r = locate(stem)
            if not r:
                print(f"{stem:<40s}   (no result)")
                continue
            asr = f"{r['asr_span'][0]:.0f}-{r['asr_span'][1]:.0f}s"
            tie = f"{r['tier_span'][0]:.0f}-{r['tier_span'][1]:.0f}s"
            flag = ""
            if r["asr_span"][0] - r["tier_span"][1] > 5 or \
               r["tier_span"][0] - r["asr_span"][1] > 5:
                flag = "   <-- DISJOINT"
            print(f"{stem:<40s} {r['lab_content']:9d} {r['matched']:8d} "
                  f"{asr:>22s}  {tie:>18s}{flag}")
        return 0

    rows = screen(stems)
    floor_rows = screen(stems, trunc=a.floor)
    cov = np.array([r["cover"] for r in rows])
    fcov = np.array([r["cover"] for r in floor_rows])
    print(f"{len(rows)} recordings screened\n")
    print("COVERAGE = speech inside the aligned extent / all speech in the file")
    print(f"  measured   median {np.median(cov):.4f}   "
          f"p10 {np.percentile(cov, 10):.4f}   min {cov.min():.4f}")
    print(f"  floor arm  median {np.median(fcov):.4f}   "
          f"(same files, tier truncated by {a.floor:.0%} -- the metric CAN fail)")
    for thr in (0.99, 0.95, 0.90, 0.80, 0.60):
        n = int((cov < thr).sum())
        print(f"  below {thr:.2f}: {n:3d} recordings "
              f"({n / len(rows):.1%})")
    print(f"\nworst {a.worst} by uncovered speech:")
    print(f"{'stem':<40s} {'wav':>7s} {'tier':>7s} {'speech':>7s} "
          f"{'pre':>6s} {'post':>7s} {'cover':>6s}")
    for r in sorted(rows, key=lambda x: -x["out_s"])[:a.worst]:
        print(f"{r['stem']:<40s} {r['wav_s']:7.1f} {r['tier_s']:7.1f} "
              f"{r['speech_s']:7.1f} {r['pre_s']:6.1f} {r['post_s']:7.1f} "
              f"{r['cover']:6.3f}")
    tot_out = sum(r["out_s"] for r in rows)
    print(f"\n{tot_out / 60:.1f} minutes of speech sit outside an aligned "
          f"extent, across {sum(1 for r in rows if r['out_s'] > 2)} recordings "
          f"with more than 2 s of it.")
    REPORT.write_text(json.dumps({"rows": rows,
                                  "floor_trunc": a.floor,
                                  "floor_median": float(np.median(fcov))},
                                 indent=1), encoding="utf-8")
    print(f"-> {REPORT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
