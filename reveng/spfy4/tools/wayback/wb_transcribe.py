#!/usr/bin/env python3
"""Whisper-transcribe Wayback audio, for MATCHING only -- never for synthesis.

⚠ The transcript is a DISCRIMINATOR, not engine input. It is used to decide
which of N candidate IEM issuances a recording speaks. The verbatim IEM product
remains the text; ASR never enters the synthesis path
(feedback verify transcript before measuring).

⚠ ONE GPU WORKER. 24 parallel workers previously took the display driver down
with a TDR. faster-whisper already uses the GPU efficiently within a single
process; more processes buy nothing and risk the machine.

Resumable: an audio file with an existing sidecar is skipped unless --force.

    python wb_transcribe.py --valset          # the 26 control pairs only
    python wb_transcribe.py --all             # everything with a resolved text
    python wb_transcribe.py --all --model medium.en
"""
import argparse
import json
import sys
import time
from pathlib import Path
from paths import (REPO, TOOLS, HERE, DATA, SCRATCH, CRS, BUILD,  # noqa: F401
                   SYNTH_EXE, ensure)

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

VALSET = SCRATCH / r"wb_valset.json"
from paths import WHISPER as OUT     # noqa: E402  -- GPU output is not scratch


def sidecar_for(audio):
    a = Path(audio)
    return OUT / a.parent.name / (a.stem + ".json")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--valset", action="store_true",
                    help="only the forced-pairing control set")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--speaker", default=None,
                    help="transcribe EVERY recording of this speaker from "
                         "split.json, including ones with no product text -- "
                         "voice BUILDING needs the audio labelled, and does "
                         "not care whether the product was ever recovered")
    ap.add_argument("--model", default="large-v3")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()

    if not VALSET.is_file():
        print(f"missing {VALSET}; run wb_valset.py first", file=sys.stderr)
        return 1
    data = json.loads(VALSET.read_text(encoding="utf-8"))
    if a.speaker:
        from wb_zone_cards import speakers
        spk = speakers()
        rows = [{"audio": p, "digest": Path(p).stem, "office": Path(p).parent.name,
                 "stem": Path(p).stem, "timestamp": ""}
                for p, s in sorted(spk.items()) if s == a.speaker]
        print(f"speaker={a.speaker}: {len(rows)} recordings in split.json")
    elif a.valset:
        rows = data["forced"]
    elif a.all:
        rows = data["all"]
    else:
        print("pick --valset, --all or --speaker", file=sys.stderr)
        return 1

    # Decoy texts have no audio of their own; only real captures are decoded.
    seen, jobs = set(), []
    for r in rows:
        if r["audio"] in seen:
            continue
        seen.add(r["audio"])
        sc = sidecar_for(r["audio"])
        if sc.is_file() and not a.force:
            continue
        jobs.append(r)
    if a.limit:
        jobs = jobs[:a.limit]
    print(f"{len(rows)} rows, {len(seen)} distinct audio, {len(jobs)} to do")
    if not jobs:
        print("nothing to transcribe")
        return 0

    from faster_whisper import WhisperModel
    print(f"loading {a.model} on cuda ...")
    t0 = time.time()
    model = WhisperModel(a.model, device="cuda", compute_type="float16")
    print(f"  loaded in {time.time()-t0:.1f}s")

    done = 0
    t0 = time.time()
    for r in jobs:
        audio = r["audio"]
        try:
            segs, info = model.transcribe(
                audio,
                language="en",
                beam_size=5,
                vad_filter=True,
                # Repetitive forecast boilerplate makes the decoder loop and
                # invent text when it is allowed to condition on its own
                # output. Numbers are the signal here, so a hallucinated tail
                # is not a cosmetic problem.
                condition_on_previous_text=False,
            )
            segs = list(segs)
        except Exception as e:  # noqa: BLE001 - one bad file must not stop a run
            print(f"  FAIL {Path(audio).name}: {type(e).__name__}: {e}")
            continue
        text = " ".join(s.text.strip() for s in segs).strip()
        sc = sidecar_for(audio)
        sc.parent.mkdir(parents=True, exist_ok=True)
        sc.write_text(json.dumps({
            "audio": audio, "digest": r["digest"], "office": r["office"],
            "stem": r["stem"], "timestamp": r["timestamp"],
            "model": a.model, "duration": round(info.duration, 2),
            "text": text,
            "segments": [{"start": round(s.start, 2),
                          "end": round(s.end, 2),
                          "text": s.text.strip()} for s in segs],
        }, indent=1), encoding="utf-8")
        done += 1
        el = time.time() - t0
        print(f"  [{done}/{len(jobs)}] {Path(audio).name}  "
              f"{info.duration:6.1f}s audio  {el/done:5.1f}s/file avg")

    print(f"\n{done} transcribed in {time.time()-t0:.0f}s -> {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
