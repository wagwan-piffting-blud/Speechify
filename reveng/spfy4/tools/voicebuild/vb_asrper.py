#!/usr/bin/env python3
"""The metric that actually decides Donna: PHONE error, not word error.

Word error against the FE's own output badly overstates ASR's failure here,
because the two use different orthography for identical audio:

    FE   "dot tea doubleyou cea watches"      ASR  "dot twc watches"
    FE   "ten keigh tea or less"              ASR  "10KT or less"
    FE   "ess ay tea"                         ASR  "SAT"

Those are the same utterance. And for building a voice the FE's spelling is not
what is needed -- the ASR text is going to be fed BACK through the front end,
and `TWC` expands to "tea doubleyou cea" on its own. So the question is not
whether Whisper wrote the same words, it is whether

    ASR text -> FE -> phones

reproduces the phone stream the engine actually spoke. That stream is in the
`.fe` sidecar, exact and ASR-free, so this is measurable per recording.

Phone error rate is also the RIGHT gate: a unit is labelled by its phone, so
phone agreement is precisely what decides whether a unit's label describes its
audio.

    python vb_asrper.py --model large-v3 --n 60
"""
import argparse
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import DATA, REPO  # noqa: E402
import vb_fe  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def edit_rate(a, b):
    """Levenshtein(a, b) / len(a) -- error rate against the TRUE stream."""
    if not a:
        return 0.0 if not b else 1.0
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1,
                           prev[j - 1] + (x != y)))
        prev = cur
    return prev[len(b)] / len(a)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", default="jillrt")
    ap.add_argument("--model", default="large-v3")
    ap.add_argument("--n", type=int, default=60)
    ap.add_argument("--vcf", default=None)
    a = ap.parse_args()

    src = DATA / f"vb_asrceiling_{a.model.replace('.','_')}.json"
    if not src.is_file():
        print(f"missing {src}; run vb_asrceiling.py --model {a.model} first",
              file=sys.stderr)
        return 1
    rows = json.loads(src.read_text(encoding="utf-8"))[:a.n]
    rdir = REPO / "reveng" / "en-US" / a.voice / "output" / "render"
    vcf = a.vcf or str(REPO / "en-US" / "jill" / "jill.vcf")

    hyps = [r["hyp"] for r in rows]
    print(f"{len(rows)} recordings -> front end ({os.path.basename(vcf)})")
    bodies = vb_fe.host_bodies(hyps, vcf)

    out = []
    for r, body in zip(rows, bodies):
        ref = [p for p in vb_fe.parse_block(
            (rdir / f"{r['stem']}.fe").read_text(encoding="utf-8",
                                                 errors="replace"),
            keep_pau=True) if p is not vb_fe.BREAK]
        hyp = [p for p in vb_fe.parse_block(body or "", keep_pau=True)
               if p is not vb_fe.BREAK]
        if not ref:
            continue
        out.append({**r, "per": edit_rate(ref, hyp),
                    "nref_ph": len(ref), "nhyp_ph": len(hyp)})

    if not out:
        print("nothing scored", file=sys.stderr)
        return 1
    per = np.array([r["per"] for r in out])
    wer = np.array([r["wer"] for r in out])
    print(f"\n  PHONE error rate: median {100*np.median(per):.1f}%  "
          f"mean {100*per.mean():.1f}%  p90 {100*np.percentile(per,90):.1f}%")
    print(f"  (word error on the same set: median {100*np.median(wer):.1f}%)")
    for lo, hi in ((0, 0.02), (0.02, 0.05), (0.05, 0.10), (0.10, 1e9)):
        k = int(np.sum((per >= lo) & (per < hi)))
        lbl = f"{100*lo:.0f}-{100*hi:.0f}%" if hi < 1e9 else ">=10%"
        print(f"    PER {lbl:<8s} {k:4d}  ({100.0*k/len(out):5.1f}%)")

    lp = np.array([r["logprob"] for r in out])
    if lp.std() > 1e-6:
        print(f"\n  corr(avg_logprob, PER) = {np.corrcoef(lp, per)[0,1]:+.3f}")
    print(f"\n  {'gate on logprob':<22s} {'kept':>7s} {'median PER':>11s} "
          f"{'p90 PER':>9s}")
    for q in (0, 25, 50, 60, 70, 80):
        thr = np.percentile(lp, q)
        sel = lp >= thr
        if sel.sum() >= 3:
            print(f"  keep top {100-q:3d}% (lp>={thr:+.2f}) "
                  f"{int(sel.sum()):6d} {100*np.median(per[sel]):10.1f}% "
                  f"{100*np.percentile(per[sel],90):8.1f}%")
    dst = DATA / f"vb_asrper_{a.model.replace('.','_')}.json"
    dst.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(f"\n  wrote {dst}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
