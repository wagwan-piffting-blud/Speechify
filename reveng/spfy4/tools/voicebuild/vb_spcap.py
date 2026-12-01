#!/usr/bin/env python3
"""Capture the engine's own per-slot `sp` and `ctx` targets for every render.

The five `sp_*` bytes in a unit record are column indices into the VCF's
proscost matrices. Measured on shipped voices they are **1-based and never
zero** (tom: syl_in_phrase 1..8, syl_type 1..7, word_in_phrase 1..5,
syl_in_word 1..6), so the zeros `vb_build1.py` was writing are not merely
uninformative -- they are out of range, and the prosody cost collapses to a
constant that contributes nothing to selection.

`spfy_derive_sp_targets` computes these from the FE utterance structure, and
reimplementing several hundred lines of slot-tree traversal in Python to
reproduce it would be its own source of bugs. The engine already prints the
answer: with SPFY_SYNTH_DEBUG=1 each half-phone slot emits

    {"hp":31,"post":39,"ctx":[55,13,73,65,65],"sp":[5,7,3,6,5],...}

so this asks the engine and stores the result. It also captures `ctx`, which
independently checks the prsl keys built from slot_ctx.c's formula -- the two
are derived by completely different code paths.

    python vb_spcap.py                 # -> <id>.sp beside each render
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))

from paths import BUILD, DATA, EXE, REPO  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

SYNTH = BUILD / "src" / "cli" / f"spfy_synth{EXE}"
CORPUS = DATA / "vb_corpus.json"
DEFAULT_DIR = REPO / "reveng" / "en-US" / "jillrt" / "output" / "render"
_STRIP = re.compile(r'["“”]')
_SLOT = re.compile(r'^\{"hp":(\d+),.*?"ctx":\[([0-9,]+)\],"sp":\[([0-9,]+)\]')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", default="jill")
    ap.add_argument("--dir", default=str(DEFAULT_DIR))
    ap.add_argument("--workers", type=int, default=min(24, os.cpu_count() or 4))
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--texts-dir", default=None,
                    help="take texts from <stem>.txt here instead of the "
                         "render corpus (for audio we did not render)")
    a = ap.parse_args()

    vd = REPO / "en-US" / a.voice
    vin, vdb, vcf = (vd / f"{a.voice}.vin", vd / f"{a.voice}8.vdb",
                     vd / f"{a.voice}.vcf")
    for p in (SYNTH, vin, vdb, vcf, CORPUS):
        if not p.is_file():
            print(f"missing {p}", file=sys.stderr)
            return 1

    out_dir = Path(a.dir)
    if a.texts_dir:
        # ⚠ The sp/ctx targets are a property of the TEXT -- syllable and word
        # position -- not of the voice, so capturing them by running Donna's
        # own text through the synth gives exactly the targets her recordings
        # correspond to. Without them every sp field is 0, which puts the
        # prosody cost out of range (they are 1-BASED on every shipped voice)
        # and it contributes nothing to selection.
        td = Path(a.texts_dir)
        rows = [{"id": p.stem,
                 "text": p.read_text(encoding="utf-8", errors="replace")}
                for p in sorted(td.glob("*.txt"))]
    else:
        rows = json.loads(CORPUS.read_text(encoding="utf-8"))["rows"]
    jobs = [r for r in rows
            if (out_dir / f"{r['id']}.wav").is_file()
            and (a.force or not (out_dir / f"{r['id']}.sp").is_file())]
    if a.limit:
        jobs = jobs[:a.limit]
    print(f"{len(jobs):,} renders to capture -> {out_dir}")
    if not jobs:
        print("nothing to do")
        return 0

    scratch = Path(tempfile.mkdtemp(prefix="vb_spcap_"))

    def one(r):
        # ⛔ KEY ON THE THREAD, NOT `id(r) % 97` -- see the same fix and its
        # measurement in vb_fecap.py. Colliding jobs shared one temp .txt, so a
        # worker could capture slots for another stem's sentence; sp and the
        # phone stream would then sit on different indices, which is the exact
        # failure the latin-1 comment below guards a different route to.
        tag = threading.get_ident()
        tmp = scratch / f"{tag}.wav"
        txt = scratch / f"{tag}.txt"
        text = _STRIP.sub("", r["text"]).strip()
        # ⛔ THE ENGINE EMITS LATIN-1 -- see the same fix in vb_fecap.py. The
        # slot stream must come from the SAME text the .fe did, or sp and the
        # phone stream land on different indices.
        txt.write_text(text, encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
        env["SPFY_SYNTH_DEBUG"] = "1"
        p = subprocess.run([str(SYNTH), str(vin), str(vdb), str(vcf),
                            "-f", str(txt), str(tmp)], capture_output=True,
                           env=env, timeout=300)
        p_out = p.stdout.decode("latin-1")
        p_err = p.stderr.decode("latin-1")
        # ⚠ APPEND in encounter order; do NOT key by "hp". The engine's hp
        # index restarts at 0 for every PHRASE, so a dict keyed on it silently
        # loses one phrase's slots to the next. Single-phrase carriers looked
        # perfect while multi-phrase prose lost 20-44 segments apiece --
        # 174,821 FE phones against 100,949 recovered slots.
        ordered = []
        for line in (p_out + "\n" + p_err).splitlines():
            m = _SLOT.match(line.strip())
            if not m:
                continue
            ordered.append({"ctx": [int(x) for x in m.group(2).split(",")],
                            "sp": [int(x) for x in m.group(3).split(",")]})
        if not ordered:
            return r["id"], False
        (out_dir / f"{r['id']}.sp").write_text(
            json.dumps(ordered, separators=(",", ":")), encoding="utf-8")
        return r["id"], True

    done = fail = 0
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        for fut in as_completed([ex.submit(one, r) for r in jobs]):
            _rid, ok = fut.result()
            done += 1
            fail += (not ok)
            if done % 5000 == 0 or done == len(jobs):
                el = time.time() - t0
                print(f"  [{done:,}/{len(jobs):,}] {el:6.0f}s  "
                      f"{done/max(el,1e-9):6.1f}/s  {fail} without slots")
    print(f"\n{done-fail:,} captured, {fail} produced no slot lines "
          f"in {time.time()-t0:.0f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
