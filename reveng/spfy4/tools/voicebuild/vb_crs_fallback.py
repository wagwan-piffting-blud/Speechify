#!/usr/bin/env python3
"""Add the TRANSCRIPT-routed half of a CRS corpus, and record which is which.

`vb_donna_corpus.py` builds only the recordings whose archived product text can
be resolved to the section that was spoken. On Tom that is 430 of 1,348: the
other 918 either have no archived product at all (per-transmitter channel cuts
that were never disseminated) or no section that matches well enough to trust.

Donna reached 304 of 304 the same way this tool works -- `vb_donna_fallback.py`
re-wrote the stragglers from their Whisper transcript. What is added here is
that the routing is recorded up front for the whole corpus instead of being
patched in after an aligner refuses, so every recording's text provenance is a
fact on disk rather than an inference.

⚠ WHY THIS IS ALLOWED, AND WHERE IT IS NOT. The transcript describes the audio
it came from. That makes it a sound ALIGNMENT LABEL and an inadmissible
synthesis reference for that same recording -- scoring a render of it against
it is circular and it wins by construction ([[feedback_crs_text_layers]]). The
manifest exists so a later measurement can exclude the asr-routed half rather
than discovering the circularity afterwards.

⚠ The transcript is NOT normalised. The front end does its own rewriting and
pre-empting it labels the audio with words it does not contain
([[feedback_txt_is_ground_truth_not_fe]]).

After this, regenerate the sidecars over the WHOLE dir:

    vb_fecap --voice tom --dir D --texts-dir D
    make_labs_dir D
    vb_spcap --voice tom --dir D --texts-dir D
    vb_f0    --dir D --method harvest --f0-min .. --f0-max ..

    py vb_crs_fallback.py --speaker tom --voice crstomrt
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import BY_SPEAKER, REPO      # noqa: E402
import vb_sectmatch as SM               # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

NAME = re.compile(r"^([a-z0-9]+)_(\d{14})_(.+)\.mp3$", re.I)


def convert(job):
    src, dst, txt = job
    wav = dst.with_suffix(".wav")
    if not wav.is_file():
        p = subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
             "-i", str(src), "-ac", "1", "-ar", "8000", "-sample_fmt", "s16",
             str(wav)], capture_output=True, text=True)
        if p.returncode != 0:
            return (src.name, 0.0, (p.stderr or "")[:120])
    try:
        with wave.open(str(wav)) as w:
            dur = w.getnframes() / float(w.getframerate())
    except (OSError, wave.Error) as e:
        return (src.name, 0.0, str(e)[:120])
    dst.with_suffix(".txt").write_text(txt, encoding="utf-8")
    return (src.name, dur, None)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--speaker", default="tom")
    ap.add_argument("--voice", default="crstomrt")
    ap.add_argument("--min-chars", type=int, default=40,
                    help="a transcript shorter than this is a fragment, not a "
                         "label; the recording is left out rather than "
                         "aligned against a stub")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=min(24, os.cpu_count() or 4))
    ap.add_argument("--all", action="store_true",
                    help="⭐ route EVERY recording through its transcript, "
                         "overwriting product-route .txt as well. Use when the "
                         "product text has been measured to disagree with the "
                         "audio: Tom's section-matched text runs a median 10.2%% "
                         "word error against the ASR where Mara's hand-resolved "
                         "text runs 0.0%%, and MFA aligns wrong words into a "
                         "self-consistent TextGrid that no align audit can see")
    a = ap.parse_args()

    out = REPO / "reveng" / "en-US" / a.voice / "output" / "audio"
    out.mkdir(parents=True, exist_ok=True)
    have = set() if a.all else {p.stem for p in out.glob("*.txt")}
    print(f"{len(have):,} already in the corpus (product route)"
          + ("   [--all: rewriting every recording]" if a.all else ""))

    adir = Path(BY_SPEAKER) / a.speaker
    jobs, no_tr, short = [], 0, 0
    for p in sorted(adir.glob("*.mp3")):
        m = NAME.match(p.name)
        if not m or p.stem in have:
            continue
        t = SM.whisper_text(m.group(1).lower(), m.group(2), m.group(3))
        t = (t or "").strip()
        if not t:
            no_tr += 1
            continue
        if len(t) < a.min_chars:
            short += 1
            continue
        jobs.append((p, out / p.stem, t))
    if a.limit:
        jobs = jobs[:a.limit]
    print(f"  {len(jobs):,} to add on the transcript route")
    print(f"  {no_tr:,} still have NO transcript -- run vb_crs_asr.py first")
    print(f"  {short:,} transcripts under {a.min_chars} chars, skipped")
    if not jobs:
        return 0

    t0 = time.time()
    ok, secs, bad = 0, 0.0, []
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        for nm, dur, err in ex.map(convert, jobs):
            if err:
                bad.append((nm, err))
            else:
                ok += 1
                secs += dur
    print(f"  {ok:,} converted, {secs/3600.0:.2f} h in {time.time()-t0:.1f}s")
    for nm, err in bad[:6]:
        print(f"  ⛔ {nm}: {err}", file=sys.stderr)

    added = {j[1].name for j in jobs}
    routes = {s: ("asr" if s in added else "product")
              for s in {p.stem for p in out.glob("*.txt")}}
    man = out.parent / "routes.json"
    man.write_text(json.dumps(routes, indent=1, sort_keys=True),
                   encoding="utf-8")
    n_p = sum(1 for v in routes.values() if v == "product")
    print(f"\n  routes.json: {n_p:,} product, {len(routes)-n_p:,} asr "
          f"-> {man}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
