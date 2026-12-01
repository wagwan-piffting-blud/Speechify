#!/usr/bin/env python3
"""How accurate is ASR on THIS audio? Measure before building anything on it.

Product matching is closed: 92.9% of Donna's unmatched recordings want CRS
products (HWR, SUN, EXT, TID, MOO, SYN) that were assembled locally and never
transmitted, so no archive holds them. The remaining route is to transcribe,
which is only viable if the transcript is accurate enough to label units --
and that is measurable rather than a matter of hope.

Our own renders are the ruler. They are 8 kHz Speechify output, the same
acoustic domain as Donna's CRS recordings, and the FRONT END recorded exactly
which words it spoke, so the reference is engine-exact and ASR-free.

⚠ The reference is the FE's REALIZED words, never the input text: the FE says
"thirty s" for `30s` and E-M-P-H for `mph`, so scoring against raw text would
charge ASR for the engine being right. That distinction is why `.lab` files are
built from `.fe` in the first place.

Reports WER overall and per length, plus the confidence signals Whisper itself
emits -- those are what any per-recording gate would have to be built from.

    python vb_asrceiling.py --n 60
    python vb_asrceiling.py --n 60 --model medium.en
"""
import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import DATA, REPO  # noqa: E402
import vb_fe  # noqa: E402
from vb_asrcheck import norm, wer  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", default="jillrt")
    ap.add_argument("--n", type=int, default=60)
    ap.add_argument("--model", default="small.en")
    ap.add_argument("--device", default="cpu", choices=("cpu", "cuda"))
    # ⚠ Domain matters more than model size here. The corpus is mostly "say X
    # again" coverage carriers built around invented words (chiaoscuro,
    # hugill); ASR failing those says nothing about weather prose, which is
    # what Donna actually reads. `exi` are the product sentences.
    ap.add_argument("--prefix", default="exi",
                    help="stem prefix to score; '' for all")
    a = ap.parse_args()

    rdir = REPO / "reveng" / "en-US" / a.voice / "output" / "render"
    stems = json.loads(
        (DATA / "vb_selection.json").read_text(encoding="utf-8"))["ids"]
    rnd = __import__("random").Random(5)
    stems = [s for s in stems
             if s.startswith(a.prefix)
             and (rdir / f"{s}.wav").is_file() and (rdir / f"{s}.fe").is_file()]
    stems = rnd.sample(stems, min(a.n, len(stems)))
    print(f"{len(stems)} renders, reference = the FE's own realized words")

    from faster_whisper import WhisperModel
    if a.device == "cuda":
        m = WhisperModel(a.model, device="cuda", compute_type="float16")
    else:
        m = WhisperModel(a.model, device="cpu", compute_type="int8",
                         cpu_threads=min(16, os.cpu_count() or 4))
    print(f"{a.model} on {a.device}\n")

    rows = []
    for s in stems:
        ref = " ".join(vb_fe.parse_words(
            (rdir / f"{s}.fe").read_text(encoding="utf-8", errors="replace")))
        if not ref.strip():
            continue
        segs, _info = m.transcribe(str(rdir / f"{s}.wav"), language="en",
                                   beam_size=5)
        text, lp, nsp, dur = [], [], [], 0.0
        for seg in segs:
            text.append(seg.text)
            lp.append(getattr(seg, "avg_logprob", 0.0))
            nsp.append(getattr(seg, "no_speech_prob", 0.0))
            dur = max(dur, getattr(seg, "end", 0.0))
        hyp = " ".join(text)
        rows.append({
            "stem": s, "wer": wer(ref, hyp), "nref": len(norm(ref)),
            "logprob": float(np.mean(lp)) if lp else 0.0,
            "nospeech": float(np.mean(nsp)) if nsp else 0.0,
            "dur": dur, "ref": ref, "hyp": hyp,
        })

    if not rows:
        print("nothing scored", file=sys.stderr)
        return 1
    w = np.array([r["wer"] for r in rows])
    print(f"  WER vs the FE's words: median {100*np.median(w):.1f}%  "
          f"mean {100*w.mean():.1f}%  p90 {100*np.percentile(w,90):.1f}%")
    for lo, hi in ((0, 0.05), (0.05, 0.10), (0.10, 0.20), (0.20, 1e9)):
        k = int(np.sum((w >= lo) & (w < hi)))
        lbl = f"{100*lo:.0f}-{100*hi:.0f}%" if hi < 1e9 else ">=20%"
        print(f"    WER {lbl:<8s} {k:4d}  ({100.0*k/len(rows):5.1f}%)")

    n = np.array([r["nref"] for r in rows])
    for lo, hi, lbl in ((0, 20, "<20 words"), (20, 60, "20-59"),
                        (60, 10 ** 9, ">=60")):
        sel = (n >= lo) & (n < hi)
        if sel.any():
            print(f"  {lbl:<10s} n={int(sel.sum()):3d}  "
                  f"median WER {100*np.median(w[sel]):.1f}%")

    # Do Whisper's own signals predict its errors? A gate needs one that does.
    lpv = np.array([r["logprob"] for r in rows])
    if lpv.std() > 1e-6:
        c = float(np.corrcoef(lpv, w)[0, 1])
        print(f"\n  corr(avg_logprob, WER) = {c:+.3f}  "
              f"(a usable gate needs this strongly negative)")
        good = lpv >= np.percentile(lpv, 50)
        print(f"    top-half by logprob: median WER "
              f"{100*np.median(w[good]):.1f}%  vs "
              f"{100*np.median(w[~good]):.1f}% for the bottom half")

    worst = sorted(rows, key=lambda r: -r["wer"])[:3]
    for r in worst:
        print(f"\n  WER {100*r['wer']:.0f}%  {r['stem']}")
        print(f"    REF {r['ref'][:110]}")
        print(f"    HYP {r['hyp'][:110]}")
    out = DATA / f"vb_asrceiling_{a.model.replace('.','_')}.json"
    out.write_text(json.dumps(rows, indent=1), encoding="utf-8")
    print(f"\n  wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
