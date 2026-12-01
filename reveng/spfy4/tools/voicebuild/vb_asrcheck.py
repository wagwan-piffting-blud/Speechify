#!/usr/bin/env python3
"""Transcribe both arms and locate WHERE the round-trip stops saying the words.

Every structural check so far passes -- selection picks the requested phone
(98.7%), the VDB spans are byte-identical to the renders they were cut from
(4,000/4,000), and the units tile their recordings apart from a bounded 2%.
None of that is what is being heard. This measures the output itself.

⚠ Whisper is a DISCRIMINATOR here, never engine input. And the reference is
not the raw text: the front end says "thirty s" for `30s` and E-M-P-H for
`mph`, so raw text would score the engine wrong for being right. Vendor Jill
rendering the SAME line through the SAME front end is the reference, and her
own WER against raw text is reported beside it as the instrument's ceiling.

Word-level timestamps locate the breakdown, which is the actual claim being
tested: coherent for roughly a second, then not.

    python vb_asrcheck.py --n 12
"""
import argparse
import json
import os
import sys
import wave

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import DATA, SCRATCH  # noqa: E402
import vb_listen as L  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def norm(s):
    keep = []
    for ch in s.lower():
        keep.append(ch if (ch.isalnum() or ch.isspace()) else " ")
    return "".join(keep).split()


def wer(ref, hyp):
    r, h = norm(ref), norm(hyp)
    if not r:
        return 0.0 if not h else 1.0
    d = np.zeros((len(r) + 1, len(h) + 1), dtype=np.int32)
    d[:, 0] = np.arange(len(r) + 1)
    d[0, :] = np.arange(len(h) + 1)
    for i in range(1, len(r) + 1):
        for j in range(1, len(h) + 1):
            d[i, j] = min(d[i - 1, j] + 1, d[i, j - 1] + 1,
                          d[i - 1, j - 1] + (r[i - 1] != h[j - 1]))
    return d[len(r), len(h)] / len(r)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=12)
    ap.add_argument("--texts", default=None,
                    help="score THESE lines (one per file line) instead of the "
                         "held-out weather corpus")
    # current arm + the one it must beat + the invariant. See vb_abc.py.
    ap.add_argument("--voices", default="jill,donnasfix,donnasfix2")
    ap.add_argument("--model", default="small.en")
    # ⭐ --device cuda WORKS as of 2026-08-17 and is much faster; the old
    # "hard exit 9" was never a CUDA problem. Python 3.8+ on Windows ignores
    # PATH when resolving an extension module's DLL dependencies, so
    # ctranslate2 could not find cublas64_12.dll though it was on disk. The
    # venv's `_spfy_cuda_dlls.pth` registers the directories at interpreter
    # start and fixes it for good.
    #
    # ⚠ Still not the default: a venv WITHOUT that hook dies by hard exit, and
    # an exit is not catchable, so no fallback can rescue it. Prove it first in
    # a throwaway process -- `python -c "import _spfy_cuda_dlls;
    # _spfy_cuda_dlls.status()"` lists the directories and checks each DLL
    # actually resolves.
    ap.add_argument("--device", default="cpu", choices=("cpu", "cuda"))
    ap.add_argument("--dir", default=None,
                    help="use existing wavs from a vb_listen output dir")
    a = ap.parse_args()

    voices = [s.strip() for s in a.voices.split(",") if s.strip()]
    outdir = a.dir or str(SCRATCH / "vb_asrcheck")
    os.makedirs(outdir, exist_ok=True)

    rows = json.loads(
        (DATA / "vb_corpus.json").read_text(encoding="utf-8"))["rows"]
    sel = set(json.loads(
        (DATA / "vb_selection.json").read_text(encoding="utf-8"))["ids"])
    held = [x for x in rows
            if x["source"] == "existing" and x["id"] not in sel
            and 6 <= len(x["text"].split()) <= 22]
    rnd = __import__("random").Random(4242)
    texts = [x["text"] for x in rnd.sample(held, min(a.n, len(held)))]

    # ⚠ THE HELD-OUT CORPUS CANNOT MEASURE A PHONE IT DOES NOT CONTAIN. It is
    # weather text, which is exactly why /zh/, /uh/, /en/ and /jh/ are missing
    # from the inventory in the first place -- over 60 of these lines the whole
    # gap-fill inventory is selected FOUR times in 7,086 units. A change aimed
    # at those phones has to be scored on text that uses them.
    if a.texts:
        texts = [ln.strip() for ln in
                 open(a.texts, encoding="utf-8").read().splitlines()
                 if ln.strip() and not ln.startswith("#")]
        print(f"{len(texts)} lines from {a.texts}")

    jobs = []
    for i, t in enumerate(texts, 1):
        for v in voices:
            p = os.path.join(outdir, f"{i:02d}_{v}.wav")
            if not os.path.isfile(p):
                jobs.append((v, t, p))
    if jobs:
        print(f"rendering {len(jobs)} files")
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=16) as ex:
            list(ex.map(lambda j: L.render(*j), jobs))

    # ⚠ ONE GPU worker. Parallel GPU workers took out the driver before.
    from faster_whisper import WhisperModel
    if a.device == "cuda":
        m = WhisperModel(a.model, device="cuda", compute_type="float16")
    else:
        m = WhisperModel(a.model, device="cpu", compute_type="int8",
                         cpu_threads=min(16, os.cpu_count() or 4))
    print(f"{a.model} on {a.device}\n")

    tr = {}
    for i, t in enumerate(texts, 1):
        for v in voices:
            p = os.path.join(outdir, f"{i:02d}_{v}.wav")
            if not os.path.isfile(p):
                continue
            segs, _info = m.transcribe(p, language="en", word_timestamps=True,
                                       beam_size=5)
            words = []
            for s in segs:
                for w in (s.words or []):
                    words.append((w.start, w.word.strip()))
            tr[(i, v)] = words

    print(f"  {'#':<3s} {'arm':<8s} {'WER vs raw':>10s} "
          f"{'WER vs jill':>11s}   transcript")
    agg = {v: [] for v in voices}
    diverge = []
    for i, t in enumerate(texts, 1):
        ref = " ".join(w for _s, w in tr.get((i, voices[0]), []))
        print(f"\n  {i:02d}  TEXT     {'':>10s} {'':>11s}   {t[:70]}")
        for v in voices:
            words = tr.get((i, v))
            if words is None:
                continue
            hyp = " ".join(w for _s, w in words)
            w_raw = wer(t, hyp)
            w_ref = wer(ref, hyp) if v != voices[0] else 0.0
            agg[v].append((w_raw, w_ref))
            print(f"      {v:<8s} {100*w_raw:9.1f}% {100*w_ref:10.1f}%   "
                  f"{hyp[:70]}")
        # Where do the two arms stop agreeing, in seconds?
        if len(voices) >= 2:
            aw = tr.get((i, voices[0]), [])
            bw = tr.get((i, voices[1]), [])
            k = 0
            while k < min(len(aw), len(bw)) and \
                    norm(aw[k][1]) == norm(bw[k][1]):
                k += 1
            if k < min(len(aw), len(bw)):
                diverge.append(bw[k][0])
            elif bw:
                diverge.append(bw[-1][0])

    print(f"\n  {'arm':<8s} {'median WER vs raw':>18s} "
          f"{'median WER vs jill':>19s}")
    for v in voices:
        if not agg[v]:
            continue
        r = np.array([x[0] for x in agg[v]])
        f = np.array([x[1] for x in agg[v]])
        print(f"  {v:<8s} {100*np.median(r):17.1f}% "
              f"{100*np.median(f):18.1f}%")
    if diverge:
        d = np.array(diverge)
        print(f"\n  the two arms first disagree at "
              f"median {np.median(d):.2f}s  "
              f"(p10 {np.percentile(d,10):.2f}s, p90 {np.percentile(d,90):.2f}s)"
              f"  n={d.size}")
    print(f"\n  wavs in {outdir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
