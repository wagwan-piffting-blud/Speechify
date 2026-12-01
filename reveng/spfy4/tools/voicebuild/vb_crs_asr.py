#!/usr/bin/env python3
"""Finish the Whisper run over a speaker's CRS haul, in the existing format.

The by-office store at `data/wayback_whisper/<office>/<ts>_<stem>.json` is what
`vb_sectmatch.whisper_text` reads. It covers every recording that had an
archived product to match against and NOTHING else -- the 480 Tom recordings
whose filenames are per-transmitter channel cuts were skipped, and those are
exactly the ones that can never have product text and therefore need the
transcript as their label.

⛔ ONE FILE PER CALL, NEVER A BATCH. `pipeline(..., batch_size>1)` contaminates
transcripts across batch elements -- 14 of 20 controls changed, with fragments
of neighbouring files bleeding across unmasked padding, and 90 of 2,555 files
came back EMPTY while another system heard 11-14 words in them. Both failure
modes are silent and produce fluent output. faster-whisper's transcribe() is
per-file by construction, which is the reason it is used here.

⚠ The transcript is a LABEL for alignment, never engine input for a prosody
comparison ([[feedback_crs_text_layers]]): it describes the audio it came from,
which is the only property MFA needs and the exact property that makes it
inadmissible as a synthesis reference for that same audio.

    py vb_crs_asr.py --speaker tom
    py vb_crs_asr.py --speaker tom --limit 20      # prove the rate first
"""
import argparse
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import BY_SPEAKER, DATA      # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

NAME = re.compile(r"^([a-z0-9]+)_(\d{14})_(.+)\.mp3$", re.I)
WHISPER = Path(DATA) / "wayback_whisper"


def digest_of(p):
    h = hashlib.sha1()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--speaker", default="tom")
    ap.add_argument("--model", default="large-v3",
                    help="must match the existing store; mixing models inside "
                         "one corpus makes the transcripts incomparable")
    ap.add_argument("--device", default="cuda")
    ap.add_argument("--compute-type", default="float16")
    ap.add_argument("--beam", type=int, default=5)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()

    adir = Path(BY_SPEAKER) / a.speaker
    todo = []
    for p in sorted(adir.glob("*.mp3")):
        m = NAME.match(p.name)
        if not m:
            continue
        office, ts, stem = m.group(1).lower(), m.group(2), m.group(3)
        out = WHISPER / office / f"{ts}_{stem}.json"
        if out.is_file() and not a.force:
            continue
        todo.append((p, office, ts, stem, out))
    if a.limit:
        todo = todo[:a.limit]
    print(f"{a.speaker}: {len(todo):,} recordings without a transcript")
    if not todo:
        return 0

    from faster_whisper import WhisperModel
    print(f"loading {a.model} on {a.device}/{a.compute_type} ...")
    model = WhisperModel(a.model, device=a.device,
                         compute_type=a.compute_type)

    t0 = time.time()
    ok = fail = 0
    audio_s = 0.0
    for i, (p, office, ts, stem, out) in enumerate(todo, 1):
        try:
            segs, info = model.transcribe(str(p), beam_size=a.beam,
                                          language="en")
            segments = [{"start": round(s.start, 3), "end": round(s.end, 3),
                         "text": s.text} for s in segs]
            text = "".join(s["text"] for s in segments).strip()
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps({
                "audio": str(p), "digest": digest_of(p), "office": office,
                "stem": stem, "timestamp": ts, "model": a.model,
                "duration": round(info.duration, 2), "text": text,
                "segments": segments}, ensure_ascii=False), encoding="utf-8")
            ok += 1
            audio_s += info.duration
        except Exception as e:
            fail += 1
            print(f"  ⛔ {p.name}: {type(e).__name__} {e}", file=sys.stderr)
        if i % 25 == 0 or i == len(todo):
            el = time.time() - t0
            print(f"  [{i}/{len(todo)}] {el:6.0f}s  {i/max(el,1e-9):4.2f}/s  "
                  f"{audio_s/max(el,1e-9):5.1f}x realtime")

    print(f"\n{ok:,} transcribed, {fail} failed, "
          f"{audio_s/3600.0:.2f} h of audio in {time.time()-t0:.0f}s")
    return 0 if not fail else 1


if __name__ == "__main__":
    sys.exit(main())
