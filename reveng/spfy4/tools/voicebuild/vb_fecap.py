#!/usr/bin/env python3
"""Capture the phone stream spfy_synth ACTUALLY used, one sidecar per render.

There are three front ends in this tree and all three disagree:

    spfy_fe_text2tagged   a default FE, no voice           48.7% of words
                                                            differ from below
    spfy_fe_host_dump     the FE the voice's VCF names      right word class,
                                                            right syllables
    spfy_synth            host_dump PLUS a reduction pass   ax->ix, ih->ix,
                                                            `ax l`->`el`, t->dx

Only the third made the audio. On "The national weather service." host_dump
says `dh ax  n ae sh ih n ax l` and the synth says `dh ix  n ae sh ix n el`.
After `build_voice_pipeline._PHONE_NORM` those are still different phones
(`ah` vs `ih`, and one has a vowel the other does not), so host_dump is not
close enough to label units with.

There is no FE-only mode, so this re-runs synthesis and throws the audio away.
That costs the same as the render did and is the only exact route. The tagged
line goes to `<id>.fe` beside the wav; nothing existing is touched.

    python vb_fecap.py
    python vb_fecap.py --dir <some render dir> --force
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
_TAGGED = re.compile(r"tagged output \(\d+ bytes\):(.*)$", re.S)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", default="jill")
    ap.add_argument("--dir", default=str(DEFAULT_DIR))
    ap.add_argument("--workers", type=int, default=min(24, os.cpu_count() or 4))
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

    from pathlib import Path
    out_dir = Path(a.dir)
    # ⚠ The .fe MUST come from the SYNTH, not from `vb_fe.host_bodies`. The
    # host_dump FE and the synth's FE disagree -- "the national" is
    # `dh ax n ae sh ih n ax l` from host_dump and `dh ix n ae sh ix n el` from
    # the synth -- so mixing them puts the phone stream and the captured sp
    # slots on different indices. Donna was built that way once: the ctx
    # cross-check came out at 42.18% against 99.70% when both come from here.
    if a.texts_dir:
        td = Path(a.texts_dir)
        rows = [{"id": p.stem,
                 "text": p.read_text(encoding="utf-8", errors="replace")}
                for p in sorted(td.glob("*.txt"))]
    else:
        rows = json.loads(CORPUS.read_text(encoding="utf-8"))["rows"]
    jobs = [r for r in rows
            if a.force or not (out_dir / f"{r['id']}.fe").is_file()]
    print(f"{len(rows):,} lines, {len(jobs):,} to capture -> {out_dir}")
    if not jobs:
        print("nothing to do")
        return 0

    scratch = Path(tempfile.mkdtemp(prefix="vb_fecap_"))

    def one(r):
        # The audio is a by-product here; each worker overwrites its own file
        # so the 2.2 GB of real renders is never at risk.
        # ⛔ KEY ON THE THREAD, NOT `id(r) % 97`. Every worker shares one PID,
        # so that expression left 97 buckets for however many jobs are in
        # flight -- and `id()` is an address, freely reused. Two jobs landing
        # in one bucket wrote the SAME temp .txt, and a worker could read the
        # other's text and capture a .fe for words its stem does not say. It is
        # a wrong-text label that no self-consistency check can see. Measured:
        # 3 of 16 control stems came back wrong at 20 workers, one of them
        # carrying a different recording's sentence entirely.
        tag = threading.get_ident()
        tmp = scratch / f"{tag}.wav"
        txt = scratch / f"{tag}.txt"
        text = _STRIP.sub("", r["text"]).strip()
        # ⛔ THE ENGINE EMITS LATIN-1, NOT UTF-8. Decoding its output as UTF-8
        # turned `<añasco` into `<a?asco` in the captured .fe -- and so in the
        # .lab derived from it -- while the FE had actually pronounced the name
        # correctly (`ax n y ae s k ow`). A label/audio split no
        # self-consistency check can see. Capture BYTES and decode latin-1,
        # which is total: every byte maps, so this can never raise or replace.
        # ⚠ -f rather than argv for the same class of reason: non-ASCII in a
        # Windows command line is not reliably preserved.
        txt.write_text(text, encoding="utf-8")
        p = subprocess.run([str(SYNTH), str(vin), str(vdb), str(vcf),
                            "-f", str(txt), str(tmp)],
                           capture_output=True, timeout=300)
        p_out = p.stdout.decode("latin-1")
        p_err = p.stderr.decode("latin-1")
        m = _TAGGED.search(p_err + "\n" + p_out)
        if not m:
            return r["id"], False
        (out_dir / f"{r['id']}.fe").write_text(m.group(1).strip(),
                                               encoding="utf-8")
        return r["id"], True

    done = fail = 0
    t0 = time.time()
    bad = []
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        for fut in as_completed([ex.submit(one, r) for r in jobs]):
            rid, ok = fut.result()
            done += 1
            if not ok:
                fail += 1
                bad.append(rid)
            if done % 5000 == 0 or done == len(jobs):
                el = time.time() - t0
                print(f"  [{done:,}/{len(jobs):,}] {el:6.0f}s  "
                      f"{done/max(el,1e-9):6.1f}/s  {fail} without a tag")

    print(f"\n{done-fail:,} captured, {fail} produced no tagged line "
          f"in {time.time()-t0:.0f}s")
    if bad:
        (DATA / "vb_fecap_failures.json").write_text(json.dumps(bad, indent=1),
                                                     encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
