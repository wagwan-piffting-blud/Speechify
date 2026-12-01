#!/usr/bin/env python3
"""Phonemise the whole shipped lexicon through the SYNTH, once, into a cache.

The coverage figures were first taken with `spfy_fe_text2tagged`, which
disagrees with the renders on 48.7% of words, while the Jill/Tom ceiling they
were read against came from the VIN — the synth's phone space. Two arms, two
different processings, which is the failure the 2026-08-08 reset was called
for. This puts both arms in the same space.

There is no FE-only mode, so each word is synthesised and the audio discarded.
125k words is roughly three quarters of an hour on 24 threads; the result is
cached as JSONL so it is paid once.

    python vb_lexfe.py
    python vb_lexfe.py --resume        # continue an interrupted run
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import BUILD, DATA, REPO  # noqa: E402
import vb_fe  # noqa: E402
import vb_coverage  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

SYNTH = BUILD / "src" / "cli" / "spfy_synth.exe"
OUT = DATA / "vb_lex_fe.jsonl"
_TAGGED = re.compile(r"tagged output \(\d+ bytes\):(.*)$", re.S)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", default="jill")
    ap.add_argument("--workers", type=int, default=min(24, os.cpu_count() or 4))
    ap.add_argument("--resume", action="store_true")
    a = ap.parse_args()

    vd = REPO / "en-US" / a.voice
    vin, vdb, vcf = (vd / f"{a.voice}.vin", vd / f"{a.voice}8.vdb",
                     vd / f"{a.voice}.vcf")
    for p in (SYNTH, vin, vdb, vcf):
        if not p.is_file():
            print(f"missing {p}", file=sys.stderr)
            return 1

    words = vb_coverage.lexicon()
    done = set()
    if a.resume and OUT.is_file():
        for line in OUT.read_text(encoding="utf-8").splitlines():
            try:
                done.add(json.loads(line)["w"])
            except (ValueError, KeyError):
                continue
    todo = [w for w in words if w not in done]
    print(f"{len(words):,} headwords, {len(done):,} cached, "
          f"{len(todo):,} to do")
    if not todo:
        print("nothing to do")
        return 0

    scratch = Path(tempfile.mkdtemp(prefix="vb_lexfe_"))

    def one(w):
        tmp = scratch / f"{abs(hash(w)) % 512}.wav"
        p = subprocess.run([str(SYNTH), str(vin), str(vdb), str(vcf), w,
                            str(tmp)], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=300)
        m = _TAGGED.search(p.stderr + "\n" + p.stdout)
        if not m:
            return w, None
        body = m.group(1)
        seq = [x for x in vb_fe.parse_block(body) if x is not vb_fe.BREAK]
        return w, seq or None

    n = fail = 0
    t0 = time.time()
    mode = "a" if (a.resume and OUT.is_file()) else "w"
    with OUT.open(mode, encoding="utf-8", newline="\n") as fh:
        with ThreadPoolExecutor(max_workers=a.workers) as ex:
            for fut in as_completed([ex.submit(one, w) for w in todo]):
                w, seq = fut.result()
                n += 1
                if seq is None:
                    fail += 1
                else:
                    fh.write(json.dumps({"w": w, "p": seq}) + "\n")
                if n % 10000 == 0 or n == len(todo):
                    fh.flush()
                    el = time.time() - t0
                    print(f"  [{n:,}/{len(todo):,}] {el:6.0f}s  "
                          f"{n/max(el,1e-9):6.1f}/s  {fail} empty")

    print(f"\n{n-fail:,} phonemised, {fail} empty in {time.time()-t0:.0f}s "
          f"-> {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
