"""Render the RECOVERED units and put the claim in front of human ears.

A recovered unit id is a hypothesis until somebody hears it. This builds a
listening set that can answer three separate questions, which are easy to
conflate:

  a. IS THERE A DIFFERENCE?   baseline vs substituted -- trivially yes, since
                              units changed. Not interesting on its own.
  b. IS IT REAL?              does the substituted render move TOWARD the S4
                              reference, rather than just away from baseline?
  c. IS IT CORRECT?           <- the only hard one.

⚠ (c) IS WHY THE RANDOM CONTROL EXISTS AND WHY THE SET IS BLINDED. Replacing
150 units with ANY other pool member will sound different from baseline, and
it may well sound "more like a different engine" purely because it is less
smooth. So the set contains two renders differing ONLY in which unit was
substituted at the identical slots:

    recovered  -- the candidate that actually won against S4's audio
    control    -- a uniformly random OTHER pool member at the SAME slots

If recovered sounds closer to the reference than control does, the recovery is
correct. If they sound equally different, we have shown (a) and nothing more.
They are written as X/Y in randomised order with the answer in KEY.md, because
knowing which is which is exactly the bias this set exists to avoid.

A NUMERIC CHECK THAT NEEDS NO EARS. S4's speech runs 1.081x longer than ours
and the engine never modifies duration, so S4's units must be LONGER
([[reference_s4_probe_nws_warning]]). If the recovery is right, the recovered
render should drift toward S4's 54.15 s while the random control should not.
Durations are printed for exactly that reason -- it is an independent
prediction the substitution either meets or fails.

    python uid_listen.py --out /home/wags/ctmp/spfy_listen/21_uid_recovery
"""
import argparse
import random
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from spfy4m import core                                     # noqa: E402
from vdb_uid import UidResolver                             # noqa: E402
from uid_gate import VIN, VDB, VCF, EXE, SR                 # noqa: E402
from uid_closed import build_rows, dump_records, audio_cache  # noqa: E402
from uid_s4 import (REF_DIR, STEM, render, sample_map,       # noqa: E402
                    remap_rows, score_all, s4_channel)


def write_override(path, subs):
    """`subs` = [(phrase, slot, uid)] -> the same NDJSON the dump emits."""
    with open(path, "w", encoding="utf-8") as fp:
        for ph, sl, u in subs:
            fp.write('{"t":"pick","phrase":%d,"slot":%d,"uid":%d}\n'
                     % (ph, sl, u))
    return path


def render_override(text, ovr, out_wav):
    import os
    env = dict(os.environ)
    env["SPFY_UID_OVERRIDE"] = str(ovr)
    subprocess.run([str(EXE), str(VIN), str(VDB), str(VCF), text,
                    str(out_wav)], capture_output=True, text=True,
                   env=env, check=False)
    return out_wav


def dur(path):
    x, _s = core.load_audio(path, sr=SR)
    return len(x) / SR


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=r"/home/wags/ctmp/spfy_listen/21_uid_recovery")
    ap.add_argument("--limit", type=int, default=5000)
    ap.add_argument("--pad", type=int, default=80)
    ap.add_argument("--mode", default="core")
    ap.add_argument("--strong", type=float, default=0.80,
                    help="winner NCC for the 'strong claims only' variant")
    ap.add_argument("--seed", type=int, default=None,
                    help="fix the X/Y assignment (default: random)")
    a = ap.parse_args()

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    text = (REF_DIR / f"{STEM}.crs.txt").read_text(encoding="utf-8").strip()
    ref_wav = REF_DIR / f"{STEM}.wav"

    tmp = Path(tempfile.mkdtemp(prefix="uidlisten_"))
    print("rendering baseline + capturing pools...")
    cands, picks, emits = dump_records(text, tmp / "base.wav", tmp / "d.jsonl")
    res = UidResolver(VIN, VDB)
    rows, forced, anchor = build_rows(cands, picks, emits, res, a.limit)
    cache = audio_cache(res, rows)
    x_base, _s = core.load_audio(tmp / "base.wav", sr=SR)
    x_s4, _s = core.load_audio(ref_wav, sr=SR)
    print(f"{len(rows)} decidable slots (dropped {forced} forced, "
          f"{anchor} anchor-expanded); {len(cache)} units decoded")

    print("mapping S3 -> S4 (DTW on CMVN-MFCC)...")
    f_s4, _mp = sample_map(x_base, x_s4)
    det = score_all(x_s4, remap_rows(rows, f_s4), res, cache, a.pad, a.mode)
    lost = [d for d in det if d["s3_rank"] != 1]
    strong = [d for d in lost if d["win_ncc"] >= a.strong]
    print(f"{len(lost)} slots where S3's pick lost; "
          f"{len(strong)} with winner NCC >= {a.strong}")

    pool_of = {(d["phrase"], d["slot"]): d["pool_uids"] for d in det}
    rng = random.Random(1234)

    def build(sel, kind):
        """kind='rec' takes the winner; kind='ctl' takes a random OTHER pool
        member -- never S3's own pick and never the winner, so the control
        differs from the recovery in the CHOICE and in nothing else."""
        subs = []
        for d in sel:
            if kind == "rec":
                u = d["winner"]
            else:
                alts = [x for x in pool_of[(d["phrase"], d["slot"])]
                        if x != d["s3_uid"] and x != d["winner"]]
                if not alts:
                    continue
                u = rng.choice(alts)
            subs.append((d["phrase"], d["slot"], u))
        return subs

    jobs = {
        "all_rec": build(lost, "rec"), "all_ctl": build(lost, "ctl"),
        "str_rec": build(strong, "rec"), "str_ctl": build(strong, "ctl"),
    }
    wavs = {}
    for name, subs in jobs.items():
        ovr = write_override(tmp / f"{name}.jsonl", subs)
        wavs[name] = render_override(text, ovr, tmp / f"{name}.wav")
        print(f"  {name}: {len(subs)} substitutions -> {dur(wavs[name]):.2f}s")

    base_wav = render(text, tmp / "baseline.wav")
    d_base, d_s4 = dur(base_wav), dur(ref_wav)

    # ⚠ UNIT CONTENT FIRST, BECAUSE WAV DURATION CANNOT ANSWER THIS.
    # Substituting breaks the engine's uid+1 runs, and a run is emitted as ONE
    # push with ONE crossfade. Splitting 729 units out of their runs adds
    # hundreds of joins, and every aligned join hands eff_ola samples to the
    # blend (measured: -198 ms over 62 pushes). The substituted renders are
    # therefore shorter for a reason that has nothing to do with which units
    # were chosen. Summing the units themselves is free of that.
    print("\nUNIT CONTENT (join-free): total sampled length of the units "
          "substituted IN vs the ones they replaced")
    content = {}
    for name, sel in (("all", lost), ("strong", strong)):
        w = sum((res.span(d["winner"]) or (0, 0))[1] for d in sel)
        s = sum((res.span(d["s3_uid"]) or (0, 0))[1] for d in sel)
        if s:
            content[name] = (w / SR, s / SR, w / s)
            print(f"  {name:8s} recovered {w/SR:6.2f}s  vs  S3 {s/SR:6.2f}s"
                  f"   ratio {w/s:.3f}")
    print(f"  S4's speech is 1.081x ours, so a ratio above 1.0 is the "
          f"direction the recovery predicts.")

    print(f"\nWAV DURATION (confounded by join count -- see above)")
    print(f"  baseline (S3)      {d_base:6.2f}s")
    print(f"  S4 reference       {d_s4:6.2f}s   (+{d_s4-d_base:.2f}s)")
    for name in ("all_rec", "all_ctl", "str_rec", "str_ctl"):
        dd = dur(wavs[name])
        print(f"  {name:18s} {dd:6.2f}s   ({dd-d_base:+.2f}s vs baseline)")
    print("  Compare *_rec against its matched *_ctl, never against the")
    print("  baseline: the pair share a substitution COUNT, so the join")
    print("  penalty is common to both and differences the identities.")

    # ---- assemble, blinding the pair that decides correctness ------------
    seed = a.seed if a.seed is not None else random.randrange(10 ** 6)
    flip = random.Random(seed).random() < 0.5
    plan = [("01_baseline_S3.wav", base_wav),
            ("02_reference_S4.wav", ref_wav)]
    x1, y1 = ("all_rec", "all_ctl") if flip else ("all_ctl", "all_rec")
    x2, y2 = ("str_rec", "str_ctl") if flip else ("str_ctl", "str_rec")
    plan += [("03_X_allslots.wav", wavs[x1]), ("04_Y_allslots.wav", wavs[y1]),
             ("05_X_strongonly.wav", wavs[x2]),
             ("06_Y_strongonly.wav", wavs[y2])]
    for dst, src in plan:
        shutil.copyfile(src, out / dst)

    # S4 through nothing, ours through S4's channel: without this the ear is
    # comparing codecs as much as units.
    s4_channel(base_wav, out / "01b_baseline_S3_via_S4_channel.wav")

    key = out / "KEY.md"
    key.write_text(
        "# UID recovery listening set — KEY (read AFTER listening)\n\n"
        f"Text: `{STEM}.crs.txt` (Melbourne FL tornado warning).\n"
        f"S4 reference is {d_s4:.2f}s; our baseline is {d_base:.2f}s "
        f"({d_s4/d_base:.4f}x).\n\n"
        "## What to listen for\n\n"
        "Compare **X** and **Y** against `02_reference_S4.wav`.\n"
        "The question is NOT 'which differs from baseline' — both do, at the\n"
        "same slots, by construction. It is **which one moves toward the\n"
        "reference**.\n\n"
        "- `03`/`04` — all slots where S3's pick lost "
        f"({len(lost)} substitutions)\n"
        f"- `05`/`06` — only winners with NCC >= {a.strong} "
        f"({len(strong)} substitutions), the defensible claims\n"
        "- `01b` is the baseline through S4's own channel, so the codec is "
        "not mistaken for a unit difference.\n\n"
        "## ⚠ What the numbers ALREADY say — read before you decide\n\n"
        "An independent, ear-free prediction has **failed**, and it bears "
        "directly on question (c).\n\n"
        "S4's speech runs **1.081x** longer than ours and the engine never "
        "modifies duration, so the units S4 used must be LONGER. But the "
        "units this recovery names are, in total sampled length:\n\n"
        + "".join(
            f"- {k}: recovered {v[0]:.2f}s vs S3 {v[1]:.2f}s — "
            f"**ratio {v[2]:.3f}**\n" for k, v in content.items())
        + "\nThat is slightly SHORT where the prediction wants >1.0. So the "
          "identities are already under suspicion even though the finding "
          "they came from — *S3's unit is absent from S4's audio* — is "
          "separately supported (NCC gap +0.334 vs a control's +0.119, and "
          "winners chaining 15.6% against a 2.4% pool baseline, p<0.0001).\n\n"
          "Read your verdict against that: if RECOVERED does NOT sound "
          "closer, it agrees with the duration evidence rather than "
          "contradicting it.\n\n"
        "## Answer\n\n"
        f"seed {seed}\n\n"
        f"- `03_X_allslots` = **{'RECOVERED' if flip else 'RANDOM CONTROL'}**\n"
        f"- `04_Y_allslots` = **{'RANDOM CONTROL' if flip else 'RECOVERED'}**\n"
        f"- `05_X_strongonly` = "
        f"**{'RECOVERED' if flip else 'RANDOM CONTROL'}**\n"
        f"- `06_Y_strongonly` = "
        f"**{'RANDOM CONTROL' if flip else 'RECOVERED'}**\n\n"
        "## How to read your own verdict\n\n"
        "| what you heard | what it means |\n"
        "| --- | --- |\n"
        "| RECOVERED clearly closer to the reference | the recovery is "
        "CORRECT, not merely different |\n"
        "| both equally unlike the reference | we have shown a difference "
        "exists and nothing about its identity |\n"
        "| RANDOM CONTROL closer | the winners are an artefact — the "
        "measurement is scoring something other than unit identity |\n"
        "| RECOVERED sounds WORSE/rougher but closer in timbre | expected: "
        "substituting units breaks the join costs the DP optimised, so "
        "judge TIMBRE and TIMING, not smoothness |\n",
        encoding="utf-8")
    print(f"\nwrote {len(plan)+1} files to {out}")
    print(f"  blinded: X/Y assignment seed {seed} (in KEY.md)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
