#!/usr/bin/env python3
"""Render the assembled corpus with plain Jill, as MFA-ready wav/lab pairs.

Jill because she is a SHIPPED voice: whatever comes out is, by definition,
what a working Speechify inventory sounds like. That is the whole point of the
round trip -- rebuild a voice from these renders and any difference from Jill
is the pipeline's, because the input is not a recording anyone has to trust.
There is no ASR, no channel, and no transcription step: the text that produced
each file IS its label, written beside it as a .lab.

Output is 8 kHz mono, which is what the engine emits and what the VDB stores.
MFA is trained at 16 kHz and will resample; that costs boundary precision and
is worth measuring rather than assuming, so align a subset first.

    python vb_render.py                     # render everything not yet done
    python vb_render.py --limit 200         # a subset, for an alignment probe
    python vb_render.py --voice jill --force
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))

from paths import BUILD, DATA, REPO  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

SYNTH = BUILD / "src" / "cli" / "spfy_synth.exe"
CORPUS = DATA / "vb_corpus.json"
# The build pipeline resolves its tree from reveng/, and everything under an
# `output` directory is gitignored, so renders land where the build wants them
# without a copy step and without entering git.
OUT_ROOT = REPO / "reveng" / "en-US"

# A double quote would break argv on Windows and buys nothing in spoken text.
_STRIP = re.compile(r'["“”]')


def voice_files(voice):
    d = REPO / "en-US" / voice
    return d / f"{voice}.vin", d / f"{voice}8.vdb", d / f"{voice}.vcf"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", default="jill")
    ap.add_argument("--out-voice", default="jillrt",
                    help="build-tree name to render into; NEVER a vendor name")
    ap.add_argument("--workers", type=int, default=min(24, os.cpu_count() or 4))
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()

    vin, vdb, vcf = voice_files(a.voice)
    for p in (SYNTH, vin, vdb, vcf, CORPUS):
        if not p.is_file():
            print(f"missing {p}", file=sys.stderr)
            return 1
    if a.out_voice in ("mara", "craig", "donna"):
        print("refusing: those directories hold vendor property only",
              file=sys.stderr)
        return 1

    rows = json.loads(CORPUS.read_text(encoding="utf-8"))["rows"]
    out_dir = OUT_ROOT / a.out_voice / "output" / "render"
    out_dir.mkdir(parents=True, exist_ok=True)

    jobs = []
    for r in rows:
        wav = out_dir / f"{r['id']}.wav"
        if wav.is_file() and not a.force:
            continue
        jobs.append((r, wav))
    if a.limit:
        jobs = jobs[:a.limit]
    print(f"{len(rows):,} corpus lines, {len(jobs):,} to render "
          f"-> {out_dir}")
    if not jobs:
        print("nothing to do")
        return 0

    def one(job):
        r, wav = job
        text = _STRIP.sub("", r["text"]).strip()
        p = subprocess.run([str(SYNTH), str(vin), str(vdb), str(vcf),
                            text, str(wav)],
                           capture_output=True, text=True, timeout=180)
        if p.returncode != 0 or not wav.is_file():
            return r["id"], False
        # The label is the text we rendered, not a transcript of it.
        wav.with_suffix(".lab").write_text(text, encoding="utf-8")
        return r["id"], True

    done = fail = 0
    t0 = time.time()
    bad = []
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        futs = [ex.submit(one, j) for j in jobs]
        for fut in as_completed(futs):
            rid, ok = fut.result()
            done += 1
            if not ok:
                fail += 1
                bad.append(rid)
            if done % 2000 == 0 or done == len(jobs):
                el = time.time() - t0
                print(f"  [{done:,}/{len(jobs):,}] {el:6.0f}s  "
                      f"{done/max(el,1e-9):6.1f}/s  {fail} failed")

    print(f"\n{done-fail:,} rendered, {fail} failed in {time.time()-t0:.0f}s")
    if bad:
        (DATA / "vb_render_failures.json").write_text(
            json.dumps(bad, indent=1), encoding="utf-8")
        print(f"  failures listed in {DATA / 'vb_render_failures.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
