#!/usr/bin/env python3
"""Choose which whole recordings go into the voice.

Two independent reasons this is required, not an optimisation:

  CORRECTNESS  `file_idx` in a unit record is a **u16**. Building from 91,774
               renders silently wrapped it at 65,536 and ~26,000 recordings'
               units pointed at the wrong audio. A voice can never hold more
               than 65,535 recordings.

  SCALE        Shipped voices carry ~1,700 units per half-phone class (tom
               1,642, jill 1,787). Our 3.1M-unit build carried 20,745 -- 12x
               a voice that demonstrably works -- which makes the join-cost
               computation and the hash chunk enormous for no quality gain.

⚠ Selection is at RECORDING granularity, never per unit. The engine's
zero-cost join is `curr_uid == prev_uid + 1 && flag_b`, so removing a unit
from the middle of a recording destroys the free path for its neighbours.
Dropping whole recordings leaves every surviving run contiguous.

The objective is coverage of the thin classes, not raw count: a corpus of
weather prose alone would pile up on `ax` and `t` and still leave `zh` and
`oy` starved. Batched greedy -- score every candidate, take the best B, rescore
-- because a strict one-at-a-time greedy over 91,774 candidates x ~4,000 picks
is 31 billion operations for a decision this insensitive.

    python vb_select.py --target 1700 --max-recordings 6000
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
import vb_vin as V  # noqa: E402
import vb_build1 as B  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

RENDER = REPO / "reveng" / "en-US" / "jillrt" / "output" / "render"
OUT = DATA / "vb_selection.json"
N_HP = 92
U16_CAP = 65535


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=str(RENDER))
    ap.add_argument("--target", type=int, default=1700,
                    help="units per half-phone class to aim for")
    ap.add_argument("--max-recordings", type=int, default=6000)
    ap.add_argument("--batch", type=int, default=200)
    a = ap.parse_args()
    if a.max_recordings > U16_CAP:
        print(f"refusing: file_idx is u16, cap is {U16_CAP:,}", file=sys.stderr)
        return 1

    from pathlib import Path
    d = Path(a.dir)
    tvin = V.Riff(V.read_encoded(REPO / "en-US" / "tom" / "tom.vin"))
    pidx = B.phone_index(tvin.get(b"feat"))

    # ⚠ Greedy coverage favours the LONGEST recordings, which is exactly the
    # forecast tables vb_audit flagged ("temperature precipitation gran
    # quivira thirty eight sixty five..."). Those lists were flagged and then
    # never actually applied anywhere; unfiltered they would be among the
    # first picks and the voice would be built on number recitation.
    banned = set()
    for f in ("vb_exclude.json", "vb_preflight.json"):
        p = DATA / f
        if not p.is_file():
            continue
        j = json.loads(p.read_text(encoding="utf-8"))
        ex = j.get("exclude", [])
        banned.update(ex if isinstance(ex, list) else ex.keys())
    print(f"excluding {len(banned):,} flagged recordings "
          f"(tables, runaways, empties)")

    # ⚠ Require the .sp sidecar too. Renders orphaned by a corpus rebuild
    # still carry a stale .fe from an earlier pass but were never in the
    # manifest vb_spcap walked, so selecting them yields units with no
    # engine sp targets at all.
    fes = [p for p in sorted(d.glob("*.fe"))
           if p.stem not in banned and p.with_suffix(".sp").is_file()]
    print(f"{len(fes):,} renders with BOTH .fe and .sp sidecars")

    ids, hists = [], []
    for p in fes:
        seq = [x for x in vb_fe.parse_block(
            p.read_text(encoding="utf-8", errors="replace"), keep_pau=True)
            if x is not vb_fe.BREAK]
        if not seq:
            continue
        h = np.zeros(N_HP, dtype=np.int32)
        for ph in seq:
            f = pidx.get(ph)
            if f is None:
                continue
            h[f * 2] += 1
            h[f * 2 + 1] += 1
        if h.sum() == 0:
            continue
        ids.append(p.stem)
        hists.append(h)
    H = np.array(hists, dtype=np.int32)
    print(f"  {H.shape[0]:,} usable, {H.sum():,} units available, "
          f"{int(np.count_nonzero(H.sum(0)))} classes present")

    counts = np.zeros(N_HP, dtype=np.int64)
    chosen = []
    alive = np.ones(H.shape[0], dtype=bool)
    while len(chosen) < a.max_recordings:
        need = np.clip(a.target - counts, 0, None)
        if not need.any():
            print("  every class reached target")
            break
        # min(H, need) so a render packed with an already-satisfied class does
        # not outscore one that supplies something scarce.
        score = np.minimum(H, need[None, :]).sum(axis=1)
        score[~alive] = -1
        if score.max() <= 0:
            print("  no remaining render improves a thin class")
            break
        take = np.argsort(-score)[:min(a.batch,
                                       a.max_recordings - len(chosen))]
        take = [i for i in take if score[i] > 0]
        for i in take:
            chosen.append(ids[i])
            counts += H[i]
            alive[i] = False

    live = counts[counts > 0]
    print(f"\nselected {len(chosen):,} recordings, {int(counts.sum()):,} units")
    print(f"  per class: median {int(np.median(live)):,}  "
          f"min {int(live.min()):,}  max {int(live.max()):,}  "
          f"({int(np.count_nonzero(counts))} populated)")
    short = [i for i in range(N_HP) if 0 < counts[i] < a.target]
    print(f"  classes still under target: {len(short)}"
          + (f"  e.g. " + ", ".join(f"hp{i}:{counts[i]}" for i in short[:6])
             if short else ""))
    empty = [i for i in range(N_HP) if counts[i] == 0]
    if empty:
        print(f"  ⚠ classes with NO units at all: {empty}")

    OUT.write_text(json.dumps({"target": a.target,
                               "n": len(chosen), "ids": sorted(chosen)},
                              indent=1), encoding="utf-8")
    print(f"\nwrote {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
