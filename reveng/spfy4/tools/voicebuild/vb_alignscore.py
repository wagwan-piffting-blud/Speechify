#!/usr/bin/env python3
"""Score an aligner against the vendors' OWN phone boundaries, per phone.

⭐ THE YARDSTICK THIS PROJECT NEVER HAD. tom and jill ship exact phone
boundaries in their unit tables, so any aligner can be measured on real human
speech in the engine's own inventory -- no hand labelling, no proxy metric,
and both arms through identical processing.

Reports MEDIAN and p90 absolute boundary error in ms, per phone, worst first.
Median because a handful of pathological utterances should not decide it, p90
because the tail is what a bad unit sounds like.

⚠ THE ARPA ARM NEEDS `--map`. `vb_dict`'s mapping turns `el` into `AH0 L` and
`en` into `AH0 N`, so the aligner emits TWO intervals where the engine has one
phone; `arpa_map.json` records which output tokens belong to which source
phone and they are merged back by position. Without that the two arms are not
comparable and the ARPA arm looks worse than it is for the wrong reason.

    py vb_alignscore.py --align /home/wags/ctmp/align_swi  --truth /home/wags/ctmp/swi_corpus/truth.json
    py vb_alignscore.py --align /home/wags/ctmp/align_arpa --truth ... \\
        --map /home/wags/ctmp/swi_corpus_arpa/arpa_map.json --label ARPA
"""
import argparse
import json
import os
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from vb_slotsrc import tg_tiers   # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

SIL = {"", "sil", "sp", "spn", "silence"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--align", required=True, help="MFA output dir")
    ap.add_argument("--truth", required=True)
    ap.add_argument("--labmap", required=True,
                    help="lab_map.json -- which TRUTH phone each lab token is. "
                         "`pau`/`xx` are not written to the labs (they are "
                         "MFA's reserved silence words), so the lab is a "
                         "SUBSET of the truth and the two cannot be zipped "
                         "without this")
    ap.add_argument("--map", default=None, help="arpa_map.json for the ARPA arm")
    ap.add_argument("--label", default=None)
    ap.add_argument("--speaker", default=None,
                    help="score only this speaker subdir -- use it to score a "
                         "speaker the model never trained on")
    ap.add_argument("--top", type=int, default=16)
    a = ap.parse_args()

    truth = json.loads(open(a.truth, encoding="utf-8").read())
    labmap = json.loads(open(a.labmap, encoding="utf-8").read())
    amap = json.loads(open(a.map, encoding="utf-8").read()) if a.map else None

    grids = {}
    for dp, _dn, fns in os.walk(a.align):
        spk = os.path.basename(dp)
        if a.speaker and spk != a.speaker:
            continue
        for fn in fns:
            if fn.endswith(".TextGrid"):
                grids[fn[:-9]] = os.path.join(dp, fn)
    print(f"{a.label or a.align}: {len(grids):,} TextGrids, "
          f"{len(truth):,} in truth")

    per = defaultdict(list)
    n_ok = n_count = n_missing = 0
    for utt, ref in truth.items():
        p = grids.get(utt)
        if p is None:
            n_missing += 1
            continue
        tt = tg_tiers(Path(p))
        # ⚠ DROP MFA's OWN SILENCE INTERVALS. It inserts them wherever optional
        # silence wins, so the tier is longer than the lab and a positional
        # zip would slide by one at the first pause.
        iv = [(s, e, lab.strip()) for s, e, lab in tt.get("phones", [])
              if lab.strip().lower() not in SIL]
        keep = labmap.get(utt)
        if not iv or keep is None:
            n_missing += 1
            continue
        if amap is not None:
            spans = amap.get(utt)
            if spans is None or (spans and spans[-1][1] > len(iv)):
                n_count += 1
                continue
            iv = [(iv[lo][0], iv[hi - 1][1], "") for lo, hi, _i in spans]
        if len(iv) != len(keep):
            n_count += 1
            continue
        n_ok += 1
        for (s, e, _lab), k in zip(iv, keep):
            ph, rs, re_ = ref[k]
            if ph in SIL:
                continue
            per[ph].append(abs(s - rs) * 1000.0)
            per[ph].append(abs(e - re_) * 1000.0)

    print(f"  scored {n_ok:,}   interval-count mismatch {n_count:,}   "
          f"no TextGrid {n_missing:,}")
    allv = np.concatenate([np.asarray(v) for v in per.values()]) \
        if per else np.array([0.0])
    print(f"\n  OVERALL boundary error: median {np.median(allv):6.1f} ms   "
          f"p90 {np.percentile(allv, 90):6.1f} ms   "
          f"n={allv.size:,}")

    rows = []
    for ph, v in per.items():
        arr = np.asarray(v)
        if arr.size < 40:
            continue
        rows.append((float(np.median(arr)), float(np.percentile(arr, 90)),
                     ph, arr.size))
    rows.sort(reverse=True)
    print(f"\n  {'phone':<6s} {'n':>8s} {'median':>9s} {'p90':>9s}   "
          f"(worst {a.top} by median)")
    for med, p90, ph, n in rows[:a.top]:
        print(f"  {ph:<6s} {n:>8,d} {med:>8.1f}  {p90:>8.1f}")
    print(f"\n  {'best':<6s}")
    for med, p90, ph, n in rows[-6:]:
        print(f"  {ph:<6s} {n:>8,d} {med:>8.1f}  {p90:>8.1f}")

    # ⭐ the three the ARPA mapping cannot represent, called out by name
    print(f"\n  the phones the ARPA collapse touches:")
    for ph in ("dx", "el", "en", "t", "ax", "ix"):
        v = per.get(ph)
        if v:
            arr = np.asarray(v)
            print(f"    {ph:<4s} {arr.size:>8,d} median {np.median(arr):6.1f}"
                  f"  p90 {np.percentile(arr, 90):6.1f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
