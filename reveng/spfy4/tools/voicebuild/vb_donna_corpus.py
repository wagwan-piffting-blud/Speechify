#!/usr/bin/env python3
"""Assemble Donna's (audio, product text) corpus -- the input to her build.

289 of her 304 recordings join to their exact product text on
office+stem+timestamp, and because her audio is CRS OUTPUT -- Speechify reading
that product -- the front end reproduces her phone stream from it exactly, the
same way it does for our own renders. So the text is the phone truth and no
transcript is involved.

Writes, per recording:

    <stem>.wav   8 kHz mono 16-bit, the rate the VDB stores
    <stem>.txt   the product text, verbatim from the IEM capture

⚠ PLACEMENT. `en-US/mara/` and `en-US/craig/` hold ONLY genuine SpeechWorks
property and "donna" is not a loophole -- Donna and Mara are the same voice.
This builds into `reveng/en-US/donnart/`, outside the vendor tree entirely.

⚠ The text is stored verbatim, NOT normalised. The FE does its own rewriting
(`30s` -> "thirty s", `mph` -> E-M-P-H) and pre-empting it would label the
audio with words it does not contain -- the exact error that cost this project
a full rebuild.

    python vb_donna_corpus.py --limit 20      # prove the rate first
    python vb_donna_corpus.py
"""
import argparse
import os
import re
import sqlite3
import subprocess
import sys
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import BY_SPEAKER, DATA, REPO  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

NAME = re.compile(r"^([a-z0-9]+)_(\d{14})_(.+)\.mp3$", re.I)


def text_for(digest):
    """UNUSED. The wayback text store holds 34 files against 1,746 rows -- the
    row is an index entry, not the content. Bodies come from the IEM cache via
    vb_sectmatch, and the SECTION has to be chosen from them; see below."""
    for base in (DATA / "wayback_text", DATA / "wayback_formatted"):
        p = base / f"{digest}.txt"
        if p.is_file():
            return p.read_text(encoding="utf-8", errors="replace")
    return None


def convert(job):
    src, dst, txt = job
    if not dst.with_suffix(".wav").is_file():
        p = subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
             "-i", str(src), "-ac", "1", "-ar", "8000", "-sample_fmt", "s16",
             str(dst.with_suffix(".wav"))],
            capture_output=True, text=True)
        if p.returncode != 0:
            return (src.name, 0.0, (p.stderr or "")[:120])
    try:
        with wave.open(str(dst.with_suffix(".wav"))) as w:
            dur = w.getnframes() / float(w.getframerate())
    except (OSError, wave.Error) as e:
        return (src.name, 0.0, str(e)[:120])
    dst.with_suffix(".txt").write_text(txt, encoding="utf-8")
    return (src.name, dur, None)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--speaker", default="donna")
    ap.add_argument("--voice", default="donnart")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--min-score", type=float, default=0.80)
    ap.add_argument("--min-margin", type=float, default=0.10)
    ap.add_argument("--workers", type=int, default=min(24, os.cpu_count() or 4))
    a = ap.parse_args()

    out = REPO / "reveng" / "en-US" / a.voice / "output" / "audio"
    out.mkdir(parents=True, exist_ok=True)

    con = sqlite3.connect(f"file:{DATA/'wayback.sqlite'}?mode=ro", uri=True)
    keyed = {}
    for office, stem, timestamp, digest in con.execute(
            "SELECT office, stem, timestamp, digest FROM texts"):
        keyed[((office or "").lower(), str(timestamp), stem)] = digest
    con.close()

    # The product body comes from the IEM cache and the SECTION is chosen by
    # matching the Whisper transcript against the product's own sections --
    # Whisper selects, the verified product supplies the words. Gate measured
    # in vb_sectmatch: at score>=0.80 / margin>=0.10 an unrelated product
    # passes 3.5% of the time, against 40% of true pairs kept.
    import vb_sectmatch as SM
    con = sqlite3.connect(f"file:{DATA/'wayback.sqlite'}?mode=ro", uri=True)
    pid_of = {}
    for office, stem, timestamp, pid in con.execute(
            "SELECT office, stem, timestamp, product_id FROM texts"):
        pid_of[((office or "").lower(), str(timestamp), stem)] = pid
    con.close()
    iem = SM.iem_index()

    adir = Path(BY_SPEAKER) / a.speaker
    jobs, no_text, no_body, no_whisper, rejected = [], 0, 0, 0, 0
    scored = []
    for p in sorted(adir.glob("*.mp3")):
        m = NAME.match(p.name)
        if not m:
            continue
        office, timestamp, stem = m.group(1).lower(), m.group(2), m.group(3)
        pid = pid_of.get((office, timestamp, stem))
        body = iem.get(pid) if pid else None
        if not body:
            no_text += 1
            continue
        heard = SM.whisper_text(office, timestamp, stem)
        if not heard:
            no_whisper += 1
            continue
        cands = SM.candidates(body, "section")
        pick = SM.choose(heard, cands, None, "order")
        if not pick:
            no_body += 1
            continue
        scored.append((pick[2], pick[3]))
        if pick[2] < a.min_score or pick[3] < a.min_margin:
            rejected += 1
            continue
        jobs.append((p, out / p.stem, pick[1].strip()))
    if a.limit:
        jobs = jobs[:a.limit]
    import numpy as np
    if scored:
        sc = np.array([s for s, _m in scored])
        print(f"section match over {sc.size} recordings: "
              f"median {np.median(sc):.3f}  p10 {np.percentile(sc,10):.3f}")
    print(f"{len(jobs):,} recordings PASS the gate "
          f"(score>={a.min_score}, margin>={a.min_margin}) -> {out}")
    print(f"  rejected {rejected}, no product {no_text}, "
          f"no whisper {no_whisper}, unparseable {no_body}")
    if not jobs:
        return 1

    import time
    t0 = time.time()
    ok, secs, bad = 0, 0.0, []
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        for i, (nm, dur, err) in enumerate(ex.map(convert, jobs), 1):
            if err:
                bad.append((nm, err))
            else:
                ok += 1
                secs += dur
            if i % max(1, len(jobs) // 8) == 0:
                el = time.time() - t0
                print(f"    {i:,}/{len(jobs):,}  {el:5.1f}s  "
                      f"{i/max(el,1e-9):5.1f}/s")
    print(f"\n  {ok:,} converted, {secs/3600.0:.2f} hours of audio "
          f"({secs/60.0:,.1f} min) in {time.time()-t0:.1f}s")
    for nm, err in bad[:8]:
        print(f"  ⛔ {nm}: {err}", file=sys.stderr)
    if bad:
        print(f"  ⛔ {len(bad)} failed", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
