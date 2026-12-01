#!/usr/bin/env python3
"""The one test that cannot saturate: HER TAKE vs OUR RENDER, blind, same words.

Every numeric instrument tried on this voice has come back either vendor-like
or saturated. `vb_taketake` showed why the newest one saturates: two genuine
human reads of the same CRS script differ by cep 15.96, and our render differs
from her read by 9.81, so a distance cannot rank what the ear can hear.

What does not saturate is the ear with a reference beside it. The listener is
not asked to describe anything, or to judge a render in the abstract against a
memory of how she should sound. Two clips, same words, same speaker, one of
them genuine. Which is the machine?

  - if the genuine clip is not reliably identified, the render is at ceiling
    for that stretch and the defect is elsewhere
  - if it is, that clip is a located defect with its own ground truth attached,
    and every candidate metric can then be scored on whether it predicted the
    ones that were caught

⛔ BLIND. Sides are shuffled per clip with a fixed seed, files are named
`NN_a` / `NN_b`, and the key is written to a separate file that is not to be
opened until the labels exist ([[project_percept_lives_in_contiguous_audio]]:
this battery overfits below ~8 marks, so label them all before reading).

⚠ Clips are drawn at the WORST divergences, which biases toward finding a
difference -- that is deliberate, it is a search, not an estimate of typical
quality. `--spread` adds matched clips from median-divergence regions so the
set contains cases that should be indistinguishable; without them a listener
who marks everything cannot be told from one who hears real defects.

    py vb_truthtest.py --voice /home/wags/ctmp/crsmara_st2Cd --stems 6 --per-stem 3
"""
import argparse
import json
import os
import random
import sys
import wave
from pathlib import Path

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)
from vb_stemclass import stem_is_synth  # noqa: E402

from vb_parallel import (read_wav, mfcc, dtw_band, render, ulaw_roundtrip,
                         SR, HOP, NFFT, AUDIO)                    # noqa: E402
from vb_sidebyside import warp_to_ref, write_wav                  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def pick_windows(sm, n_worst, n_mid, span):
    """Worst-divergence windows plus matched median-divergence ones."""
    picks = []
    score = sm.copy()
    for _ in range(n_worst):
        i = int(np.argmax(score))
        if score[i] <= 0:
            break
        picks.append((i, "worst"))
        score[max(0, i - span):i + span] = -1
    if n_mid:
        ok = np.where(score > 0)[0]
        if ok.size:
            tgt = np.median(sm[ok])
            order = ok[np.argsort(np.abs(sm[ok] - tgt))]
            for i in order:
                if score[i] <= 0:
                    continue
                picks.append((int(i), "typical"))
                score[max(0, i - span):i + span] = -1
                if sum(1 for _p, k in picks if k == "typical") >= n_mid:
                    break
    return picks


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", required=True)
    ap.add_argument("--audio", default=AUDIO)
    ap.add_argument("--out", default=r"/home/wags/ctmp/truthtest")
    ap.add_argument("--stems", type=int, default=6)
    ap.add_argument("--per-stem", type=int, default=3)
    ap.add_argument("--spread", type=int, default=2,
                    help="typical-divergence clips per stem (the control)")
    ap.add_argument("--clip-ms", type=int, default=1800)
    ap.add_argument("--max-sec", type=float, default=30.0)
    ap.add_argument("--ulaw-ref", action="store_true", default=True,
                    help="u-law the reference so storage is not the tell")
    ap.add_argument("--positions", default=None,
                    help="ANSWER_KEY.json from a previous run: reuse its "
                         "(stem, t_s) so two arms are compared at the SAME "
                         "instants and the labels are paired")
    ap.add_argument("--seed", type=int, default=91)
    a = ap.parse_args()

    # ⛔ Re-picking by divergence in a second arm would choose different
    # instants, and the two label sets would then differ in WHERE they looked
    # as well as in which build they heard. Reusing the first arm's positions
    # makes the contrast paired and the only variable the build.
    fixed = {}
    if a.positions:
        for r in json.loads(Path(a.positions).read_text(encoding="utf-8")):
            fixed.setdefault(r["stem"], []).append(float(r["t_s"]))

    aud = Path(a.audio)
    out = Path(a.out)
    if out.is_dir():
        for p in out.glob("*"):
            if p.is_file():
                p.unlink()
    out.mkdir(parents=True, exist_ok=True)
    work = out / "_work"
    work.mkdir(exist_ok=True)

    if fixed:
        stems = sorted(fixed)
    else:
        cand = []
        for p in sorted(aud.glob("*.wav")):
            if stem_is_synth(p.stem):
                continue
            w = wave.open(str(p))
            sec = w.getnframes() / float(w.getframerate())
            if sec <= a.max_sec:
                cand.append((sec, p.stem))
        cand.sort()
        step = max(1, len(cand) // a.stems)
        stems = [s for _sec, s in cand[::step][:a.stems]]

    span = max(1, int(a.clip_ms / 1000.0 * SR / HOP))
    pool = []
    for stem in stems:
        txt = (aud / f"{stem}.txt").read_text(encoding="utf-8",
                                              errors="replace").strip()
        wf, rc = render(a.voice, stem, txt, work)
        if wf is None:
            print(f"  {stem}: render failed rc={rc}")
            continue
        ref, _ = read_wav(aud / f"{stem}.wav")
        hyp, _ = read_wav(wf)
        A, _ = mfcc(ref)
        B, _ = mfcc(hyp)
        if len(A) < 16 or len(B) < 16:
            continue
        pa, pb, _c = dtw_band(A[:, 1:], B[:, 1:], 250)
        d = np.linalg.norm(A[pa, 1:] - B[pb, 1:], axis=1)
        n = len(A)
        w = warp_to_ref(pa, pb, n)
        dref = np.zeros(n)
        for i in range(n):
            sel = d[pa == i]
            if sel.size:
                dref[i] = sel.mean()
        k = max(1, int(0.15 * SR / HOP))
        sm = np.convolve(dref, np.ones(k) / k, mode="same")
        # the first and last 0.4 s are leading/trailing silence in most CRS
        # bulletins and would make an easy, uninformative pair
        edge = int(0.4 * SR / HOP)
        sm[:edge] = 0
        sm[-edge:] = 0
        if fixed:
            wins = [(min(n - 1, max(0, int(round(t * SR / HOP)) + span // 2)),
                     "paired") for t in fixed.get(stem, [])]
        else:
            wins = pick_windows(sm, a.per_stem, a.spread, span)
        for i, kind in wins:
            f0_, f1_ = max(0, i - span // 2), min(n - 1, i + span // 2)
            rs, re = f0_ * HOP, min(len(ref), f1_ * HOP + NFFT)
            hs = int(w[f0_]) * HOP
            he = min(len(hyp), int(w[f1_]) * HOP + NFFT)
            if re - rs < SR // 2 or he - hs < SR // 2:
                continue
            r_sig = ulaw_roundtrip(ref[rs:re]) if a.ulaw_ref else ref[rs:re]
            pool.append({"stem": stem, "kind": kind,
                         "t_s": round(f0_ * HOP / SR, 2),
                         "div": round(float(sm[i]), 2),
                         "her": r_sig, "ours": hyp[hs:he]})

    rng = random.Random(a.seed)
    rng.shuffle(pool)
    key = []
    for n_, c in enumerate(pool):
        sides = [("her", c["her"]), ("ours", c["ours"])]
        rng.shuffle(sides)
        for tag, (who, sig) in zip("ab", sides):
            write_wav(out / f"{n_:02d}_{tag}.wav", sig)
        key.append({"clip": f"{n_:02d}", "a": sides[0][0], "b": sides[1][0],
                    "stem": c["stem"], "kind": c["kind"], "t_s": c["t_s"],
                    "divergence": c["div"]})
    (out / "ANSWER_KEY.json").write_text(json.dumps(key, indent=2),
                                         encoding="utf-8")
    tmpl = ["# which clip is the REAL recording?",
            "# write a or b, plus a note if you can say what gave it away.",
            "# 'x' if you genuinely cannot tell -- that is a RESULT, not a "
            "failure.", ""]
    tmpl += [f"{r['clip']}  =" for r in key]
    (out / "LABELS.txt").write_text("\n".join(tmpl) + "\n", encoding="utf-8")

    nw = sum(1 for r in key if r["kind"] == "worst")
    print(f"{len(key)} blind pairs from {len(stems)} sentences "
          f"({nw} worst-divergence, {len(key) - nw} typical controls)")
    print(f"  clips  {out}\\NN_a.wav / NN_b.wav")
    print(f"  answer {out}\\LABELS.txt   (key in ANSWER_KEY.json -- "
          f"do not open first)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
