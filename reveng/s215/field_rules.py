"""Rules for the unit fields a restored unit cannot copy from its neighbours, each tested on units whose values are
known: confident units of the 2.1.5 clips, against the clip's own per-slot target features (<stem>.sp sidecar).
  1  the four position bytes (+0x0C..0x0F): how often the played unit's bytes equal the clip's target values, over all
     confident units and over the INSIDE of runs of one recording (what a gap is); and three ways to fill a hidden
     stretch inside a run: A copy the nearer kept neighbour, B the clip's target, C the neighbour when the clip puts
     the slot in the neighbour's syllable, else the target
  2  byte +0x15: against "first half of a syllable's first sound" read from the target's fifth value
  3  byte +0x13: fitted as a + b*ln(ms) on the unit's own length and on its whole sound's length
  source tom_env.sh; MTCUF_DATA=/home/wags/Documents/mtcuf/data python field_rules.py"""
import json
import sys
from collections import Counter
from pathlib import Path

import numpy as np

sys.path.insert(0, "/home/wags/Documents/Speechify/reveng/spfy4/tools/voicebuild")
import vb_vin as V  # noqa: E402

import sp_side  # noqa: E402
from tom_choice import DENSE, FE  # noqa: E402
from tom_decode import fe_struct  # noqa: E402

SRC = Path("/home/wags/Documents/Speechify/en-US/tom")
SP = Path("/mnt/d/__crs/wayback_by_speaker/tom")


def units():
    R = V.Riff((np.fromfile(SRC / "tom.vin", np.uint8) ^ np.uint8(0xCE)).tobytes())
    ver, data = V.unit_version(R)
    L = V.UNIT_LAYOUT[ver]
    return np.frombuffer(data, np.uint8).reshape(-1, L["size"]), L


def main():
    U, L = units()
    fidx = U[:, 4].astype(int) | (U[:, 5].astype(int) << 8)
    dur = U[:, 10].astype(int) | (U[:, 11].astype(int) << 8)
    agree, inside = np.zeros(4), np.zeros(4)
    n_all = n_in = 0
    rule = {"A": [0, 0], "B": [0, 0], "C": [0, 0]}
    b21 = Counter()
    bad = 0
    names = {}
    lone = [np.zeros(4), np.zeros(4), 0]
    for f in sorted(DENSE.glob("*.json")):
        stem = f.stem
        spf = SP / f"{stem}.sp"
        if not spf.exists() or not (FE / f"{stem}.fe").exists():
            continue
        st = fe_struct(FE / f"{stem}.fe")
        sp = sp_side.load(stem, st)
        sy = sp_side.syllables(sp)
        bad += sum(x is None for x in sp)
        pos = {2 * q["p"] + q["h"]: q["unit"] for q in json.loads(f.read_text())["positions"] if q["conf"] >= 1 and sp[2 * q["p"] + q["h"]] is not None}
        ss = sorted(pos)
        for s in ss:
            u = pos[s]
            agree += [int(U[u, 12 + j] == sp[s][j]) for j in range(4)]
            n_all += 1
            b21[(int(U[u, 21]), s % 2, sp[s][4], sy[s] != sy[s - 1] if s else True)] += 1
        i = 0
        while i < len(ss):
            j = i
            while j + 1 < len(ss) and ss[j + 1] == ss[j] + 1 and pos[ss[j + 1]] == pos[ss[j]] + 1 and fidx[pos[ss[j + 1]]] == fidx[pos[ss[j]]]:
                j += 1
            run = ss[i:j + 1]
            if len(run) >= 6:
                for s in run[1:-1]:
                    inside += [int(U[pos[s], 12 + k] == sp[s][k]) for k in range(4)]
                    n_in += 1
                # hide every stretch of 2..14 slots that leaves a kept unit either side
                for k in (2, 4, 6, 10, 14):
                    for a in range(1, len(run) - k):
                        left, right = run[a - 1], run[a + k]
                        for s in run[a:a + k]:
                            true = tuple(int(x) for x in U[pos[s], 12:16])
                            near = left if s - left <= right - s else right
                            ra = tuple(int(x) for x in U[pos[near], 12:16])
                            rb = tuple(sp[s][:4])
                            rc = tuple(int(x) for x in U[pos[left], 12:16]) if sy[s] == sy[left] else tuple(int(x) for x in U[pos[right], 12:16]) if sy[s] == sy[right] else rb
                            for nm, r in (("A", ra), ("B", rb), ("C", rc)):
                                rule[nm][0] += int(r == true)
                                rule[nm][1] += 1
                            if sy[s] != sy[left] and sy[s] != sy[right]:
                                lone[0] += [int(ra[q] == true[q]) for q in range(4)]
                                lone[1] += [int(rb[q] == true[q]) for q in range(4)]
                                lone[2] += 1
            i = j + 1
    print(f"{bad} slots have no partner in the sidecar and are left out")
    names = ["+0x0C", "+0x0D", "+0x0E", "+0x0F"]
    print(f"position bytes equal to the clip's target: all {n_all} confident units: " + ", ".join(f"{nm} {100 * a / n_all:.1f}%" for nm, a in zip(names, agree)))
    print(f"   inside runs of one recording ({n_in} units): " + ", ".join(f"{nm} {100 * a / n_in:.1f}%" for nm, a in zip(names, inside)))
    for nm, what in (("A", "copy the nearer kept neighbour"), ("B", "the clip's target"), ("C", "neighbour if same syllable, else target")):
        print(f"   rule {nm} ({what}): all four bytes right on {100 * rule[nm][0] / rule[nm][1]:.2f}% of {rule[nm][1]} hidden units")
    print(f"   hidden units in a syllable neither neighbour belongs to ({lone[2]}), right per byte: nearer neighbour "
          + ", ".join(f"{100 * a / lone[2]:.1f}%" for a in lone[0]) + "; target " + ", ".join(f"{100 * a / lone[2]:.1f}%" for a in lone[1]))
    print("byte +0x15 by (value, half, target fifth value, syllable starts here):")
    for k, c in sorted(b21.items(), key=lambda x: -x[1])[:24]:
        print(f"   {k}: {c}")
    # byte +0x13 against length
    pc, fb, b13 = U[:, L["pc"]], U[:, L["flag_b"]], U[:, 19].astype(float)
    both = (pc[1:] == pc[:-1]) & (fb[1:] == 1) & (dur[1:] > 0) & (dur[:-1] > 0) & (b13[1:] > 0) & (U[1:, 21] == 0)
    print(f"byte +0x13 equal in the two halves of a sound: {100 * np.mean(b13[1:][both] == b13[:-1][both]):.2f}% of {int(both.sum())} adjacent same-sound pairs")
    pair = np.flatnonzero(both & (b13[1:] == b13[:-1]))
    tot = (dur[pair] + dur[pair + 1]).astype(float)
    for nm, x in (("the unit's own length", dur[pair].astype(float)), ("the whole sound's length (both halves)", tot)):
        A = np.c_[np.log(x), np.ones(len(x))]
        co = np.linalg.lstsq(A, b13[pair], rcond=None)[0]
        e = A @ co - b13[pair]
        print(f"byte +0x13 = {co[0]:.3f} * ln(ms) {co[1]:+.3f} on {nm}: within 1 on {100 * np.mean(np.abs(e) <= 1):.1f}%, within 3 on {100 * np.mean(np.abs(e) <= 3):.1f}% of {len(pair)} sounds")
    for off in (0.0, 1.0):
        A = np.c_[np.log(tot + off), np.ones(len(tot))]
        co = np.linalg.lstsq(A, b13[pair], rcond=None)[0]
        e = np.round(A @ co) - b13[pair]
        print(f"   ln(ms + {off:.0f}): {co[0]:.4f}, {co[1]:+.4f}; rounded value exact on {100 * np.mean(e == 0):.1f}%, within 1 on {100 * np.mean(np.abs(e) <= 1):.1f}%")


if __name__ == "__main__":
    main()
