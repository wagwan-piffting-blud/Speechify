#!/usr/bin/env python3
"""Extend clipped fricative boundaries to where the frication actually ends.

MFA under-times our fricatives badly, and only some of them. Against the two
shipped voices, PHONE ms, and the share of tokens under 40 ms:

    ph      ours p10   vendor p10        ours <40 ms   vendor <40 ms
    s             30           57              55.9%            3.6%
    z             30           46              55.4%            8.1%
    sh            30           84              27.4%            1.0%
    f             40           51               8.6%            4.7%   control
    th            30           44              12.3%           11.2%   control

For /s/ and /z/ the cause is bandwidth: their energy lives at 5-8 kHz, which
does not exist in 8 kHz audio, so the acoustic model sees nothing and assigns
no time. ⚠ RE-RUNNING MFA CANNOT FIX THAT, and the standing negative agrees --
`MFA adapt + --fine_tune` measured 30.3% word error against 14.3%. So the
boundary is walked outward here through the 2.5-4 kHz band that does survive.

/sh/ survives that channel and its MEDIAN is right (110 against 108), which is
why it was first used as the control and passed. It is nonetheless broken at
the bottom: 27.4% under 40 ms against the vendor's 1.0%, concentrated in
word-initial position after silence -- "showers" 125 of 232, "chance" 36 of
263, across 21 offices. A median cannot see a bimodal distribution.

THE RULE, and every part of it is there because its absence produced a
measured error:

  * A phone is only touched if it is ALREADY SHORTER THAN THE VENDOR'S p25.
    Without this the walk chases a short tail by dragging the whole
    population: pointed at /sh/ it pushed a correct 110 ms median to 130 and
    moved 46.9% of the /f/ control from 100 to 120 against a target of 91.
  * A phone clipped down to no frication at all is measured against the FILE'S
    OWN successfully-placed sibilants, not against itself. v1 required
    `inside > 0.5` and so skipped exactly the worst cases -- the 30 ms /z/ of
    "is" has a VOWEL's spectrum.
  * A silence between two clipped sibilants is SPLIT, not taken first-come.
    "is sixty" is one continuous [z][s] blend the aligner cut a hole in:

        original   Z 42.490-42.520   "" 42.520-42.600   S 42.600-42.630
        v1         Z 42.490-42.520   "" 42.520-42.525   S 42.525-42.630
                   ^ skipped, 30 ms                     ^ took the whole gap
        now        Z 42.490-42.550   "" 42.550-42.580   S 42.580-42.630

  * The walk may cross up to `--bridge` frames below the bar. A strictly
    greedy walk cannot leave a sibilant: that /z/ is followed by two frames of
    voicing offset (-5.27, -3.42 against a bar of -1.94) and then 80 ms of
    real frication at -0.7.

⚠ THE CONTROL MUST BE REPLACED WHENEVER A TARGET IS ADDED. /sh/ and /ch/ were
the control until they became targets; /f/ and /th/ took over because their
short-phone rate already matches the vendor's, so the rule must leave them
alone -- and a walk that reaches 2.5-4 kHz plausibly could drag them, which is
what makes it a control that can fail. It currently moves their medians by
0 ms and their short-tail rate by +0.1 points.

    python vb_sfix.py                 # report only, with the f/th control
    python vb_sfix.py --write --dst audio_tg_sfix3
    python vb_sfix.py --no-relax --no-floor --bridge 0 --thr 0.45 --max 1.4
                                      # reproduce v1 exactly
"""
import argparse
import os
import re
import sys
import wave
from collections import Counter

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import REPO  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

OUT = REPO / "reveng" / "en-US" / "donnart" / "output"
TG = OUT / "audio_tg"
AUD = OUT / "audio"
DST = OUT / "audio_tg_sfix"

HOP, WIN, SR = 40, 128, 8000        # 5 ms hop, 16 ms window
# ⚠ PHONES HERE, HALF-PHONES IN THE VIN. The vendor medians quoted elsewhere --
# s 47, z 35-37 -- are `dur_like`, which is HALF a phone. At phone level that is
# s ~94 ms and z ~72. Capping at 47 throttled the repair to a 70 ms median and
# looked like an overshoot when it was still short of the target.
# vendor PHONE medians, ms. tom and jill agree within 5 ms on every one.
#
# ⚠ /sh/ AND /ch/ WERE PROMOTED FROM CONTROL TO TARGET. They were called
# correct on their MEDIAN -- ours 110 ms against jill's 110 -- and a median
# cannot see a bimodal distribution. Against the whole shape, 27.4% of our /sh/
# fall under 40 ms where jill has 1.0%, and its p10 is 30 ms against her 87.
# The short ones are concentrated in word-initial position after silence
# ("showers" 125 of 232, "chance" 36 of 263) across 21 offices, which is the
# same failure the /s/ repair addresses: the aligner hands the frication onset
# to the neighbouring silence.
TARGET = {"S": 94, "Z": 72, "SH": 108, "CH": 116}
# ⚠ THE CONTROL, and it has to be replaced whenever a target is added. /f/ and
# /th/ are broadband fricatives this same walk could plausibly drag, and their
# short-phone rate ALREADY matches jill's (+4.0 and +1.1 points, against /sh/'s
# +26.4). So they are both a fair test and one that can fail.
CONTROL = {"F": 91, "TH": 81}
# ⭐ ONLY REPAIR WHAT IS SHORT BY THE VENDOR'S OWN STANDARD -- their p25, ms.
# Without this the walk chases the short tail by dragging the whole population:
# pointed at /sh/, whose median was ALREADY RIGHT at 110 against jill's 110, it
# pushed the median to 130 and moved 46.9% of the /f/ control from 100 to 120
# against a target of 91. A phone at or above the vendor's p25 is left exactly
# where the aligner put it.
FLOOR = {"S": 74, "Z": 58, "SH": 95, "CH": 98, "F": 69, "TH": 62}
SIL = {"", "sil", "sp", "spn", "pau"}
MIN_NEIGH = 0.020                    # never shrink a neighbour below this
_HDR = re.compile(r'(item \[2\]:.*?intervals: size = )(\d+)', re.S)


def band_contrast(pcm):
    n = (len(pcm) - WIN) // HOP + 1
    if n <= 0:
        return np.zeros(0)
    idx = np.arange(WIN)[None, :] + HOP * np.arange(n)[:, None]
    sp = np.abs(np.fft.rfft(pcm[idx] * np.hanning(WIN), axis=1)) ** 2
    hi = sp[:, 40:64].sum(axis=1)        # 2.5-4 kHz
    lo = sp[:, 1:40].sum(axis=1) + 1e-9
    return np.log(hi + 1e-9) - np.log(lo)


def parse(path):
    """(text, [(xmin, xmax, label)]) for the PHONES tier, plus its span."""
    txt = path.read_text(encoding="utf-8", errors="replace")
    c = txt.find('name = "phones"')
    if c < 0:
        return txt, None, None
    pat = re.compile(r'(intervals \[\d+\]:\s*xmin = )([\d.]+)(\s*xmax = )'
                     r'([\d.]+)(\s*text = ")([^"]*)(")')
    rows = [(m.start(), m.end(), float(m.group(2)), float(m.group(4)),
             m.group(6)) for m in pat.finditer(txt, c)]
    return txt, rows, pat


def scan(b, start, limit, bar, bridge, step):
    """Furthest frame reachable from `start` while the band holds `bar`.

    ⚠ A STRICTLY GREEDY WALK CANNOT LEAVE A SIBILANT. The /z/ of "is" in
    cle_20100527235106_CLENSHNW6 is followed by two frames of voicing offset --
    -5.27, -3.42 against a bar of -1.94 -- and then 80 ms of real frication at
    -0.7. v1 stopped on the first of those two frames and the /s/ of the
    following "sixty" took the whole gap instead.

    So tolerate up to `bridge` consecutive frames below the bar, and return the
    last position that was ABOVE it -- a lookahead, not a lower bar. The
    /sh/ /ch/ control is what says whether it is too permissive.
    """
    f, last, miss = start, start, 0
    while (f - limit) * step < 0:
        if b[f - (1 if step < 0 else 0)] >= bar:
            last, miss = f + step, 0
        else:
            miss += 1
            if miss > bridge:
                break
        f += step
    return last


def load_one(tgp):
    """The expensive half: read the wav, the tier, and the band contrast once.

    Kept separate from the walk so a constants sweep pays the FFT cost once per
    recording instead of once per grid point.
    """
    wp = AUD / f"{tgp.stem}.wav"
    if not wp.is_file():
        return None
    txt, rows, _pat = parse(tgp)
    if not rows:
        return None
    with wave.open(str(wp), "rb") as w:
        pcm = np.frombuffer(w.readframes(w.getnframes()),
                            dtype="<i2").astype(np.float64)
    b = band_contrast(pcm)
    if b.size < 20:
        return None
    labs = [r[4].strip().upper().rstrip("0123456789") for r in rows]
    return txt, rows, labs, b, float(np.median(b))


def walk(data, thr_k, max_ms, targets=TARGET, relax=True, bridge=3,
         floor=True):
    txt, rows, labs, b, med = data
    xs = [r[2] for r in rows]
    xe = [r[3] for r in rows]
    moved = Counter()

    # ⭐ PASS 1: what does frication look like IN THIS FILE? An interval clipped
    # down to a sibilant's voiced onset carries a vowel's spectrum, so its own
    # `inside` is no yardstick for itself. The file's successfully-placed
    # sibilants are, and they went through identical processing.
    frames, inside = [], []
    for i, lab in enumerate(labs):
        f0, f1 = int(xs[i] * SR / HOP), int(xe[i] * SR / HOP)
        ok = lab in targets and f1 > f0 and f0 >= 1 and f1 < b.size - 1
        frames.append((f0, f1) if ok else None)
        inside.append(float(b[f0:f1].mean()) - med if ok else 0.0)
    good = [inside[i] for i, f in enumerate(frames) if f and inside[i] > 0.5]
    ref = float(np.median(good)) if good else 0.0
    moved["files_with_ref"] = 1 if good else 0

    for i, lab in enumerate(labs):
        if frames[i] is None:
            continue
        if floor and (xe[i] - xs[i]) * 1000.0 >= FLOOR.get(lab, 0.0):
            moved["already_long"] += 1
            continue
        cap = targets[lab] * max_ms / 1000.0
        f0, f1 = frames[i]
        if inside[i] > 0.5:
            level = inside[i]
        elif relax and ref > 0.0:
            level = ref
            moved["rescued"] += 1
        else:
            moved["skip_no_frication"] += 1
            continue
        bar = med + level * thr_k
        # forward
        j = i + 1
        if j < len(rows) and xe[i] - xs[i] < cap:
            room = max(0.0, (xe[j] - xs[j]) - MIN_NEIGH)
            if labs[j] in SIL:
                room = max(0.0, (xe[j] - xs[j]) - 0.005)
                # ⭐ SPLIT A SHARED GAP. "is sixty" is one continuous [z][s]
                # blend; the aligner cut a hole in the middle of it. Taking the
                # whole hole for whichever side is visited first left the /z/
                # at 30 ms against jill's 77.
                if (relax and j + 1 < len(labs) and labs[j + 1] in targets
                        and (xe[j + 1] - xs[j + 1])
                        < targets[labs[j + 1]] / 1000.0):
                    room *= 0.5
                    moved["gap_split"] += 1
            lim = min(b.size - 1, f1 + int(room * SR / HOP),
                      f0 + int(cap * SR / HOP))
            f = scan(b, f1, lim, bar, bridge, 1)
            if f > f1:
                nb = f * HOP / SR
                moved["fwd"] += 1
                moved["fwd_ms"] += int((nb - xe[i]) * 1000)
                xe[i] = xs[j] = nb
        # backward
        k = i - 1
        if k >= 0 and xe[i] - xs[i] < cap:
            room = max(0.0, (xe[k] - xs[k]) - MIN_NEIGH)
            if labs[k] in SIL:
                room = max(0.0, (xe[k] - xs[k]) - 0.005)
                if (relax and k - 1 >= 0 and labs[k - 1] in targets
                        and (xe[k - 1] - xs[k - 1])
                        < targets[labs[k - 1]] / 1000.0):
                    room *= 0.5
                    moved["gap_split"] += 1
            lim = max(1, f0 - int(room * SR / HOP), f1 - int(cap * SR / HOP))
            f = scan(b, f0, lim, bar, bridge, -1)
            if f < f0:
                nb = f * HOP / SR
                moved["bwd"] += 1
                moved["bwd_ms"] += int((xs[i] - nb) * 1000)
                xs[i] = xe[k] = nb
    return txt, rows, xs, xe, moved


def render(txt, rows, xs, xe):
    """Rewrite the phone tier's numbers in place, back to front."""
    out = txt
    for i in range(len(rows) - 1, -1, -1):
        s, e, _a, _b, lab = rows[i]
        seg = (f"intervals [{i + 1}]:\n            xmin = {xs[i]:.6f}\n"
               f"            xmax = {xe[i]:.6f}\n"
               f'            text = "{lab}"')
        out = out[:s] + seg + out[e:]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    # ⚠ TUNED ON THE VENDOR DISTRIBUTION AND THE CONTROL TOGETHER, not on a
    # median. v1's 0.45 was the loosest bar in the grid: it moved 51.2% of the
    # /sh/ and /ch/ boundaries that were ALREADY CORRECT. These constants score
    # a better fit to jill's p25/50/75/90 (11.4 ms vs 12.9) while touching the
    # control less than half as often (24.7%).
    ap.add_argument("--thr", type=float, default=0.90,
                    help="extend while the band holds this fraction of the "
                         "phone's own inside level (or the file's, if the "
                         "phone was clipped down to no frication at all)")
    # ⚠ 1.4 SCORES A BETTER AGGREGATE FIT AND IS THE WRONG ANSWER. It buys the
    # p90 tails by pushing /sh/'s median -- already correct at 110 against the
    # vendors' 108 -- to 130. Once the p25 gate means only SHORT phones are
    # touched, the right ceiling is the vendor's typical length, not 1.4x it.
    ap.add_argument("--max", type=float, default=1.0,
                    help="cap the result at this multiple of the vendor median")
    ap.add_argument("--bridge", type=int, default=2,
                    help="frames below the bar the walk may cross (5 ms each; "
                         "0 reproduces v1's greedy walk)")
    ap.add_argument("--no-floor", dest="floor", action="store_false",
                    help="attempt every phone, not only those already shorter "
                         "than the vendor's p25")
    ap.add_argument("--no-relax", dest="relax", action="store_false",
                    help="v1 behaviour: skip any phone with no frication of "
                         "its own, and let the first claimant take a gap whole")
    # ⚠ NEVER overwrite audio_tg_sfix by default. donnasfix -- the current best
    # arm at 9.1% -- was built from it, and an arm you cannot re-render is an
    # arm you cannot A/B against.
    ap.add_argument("--dst", default=None,
                    help="output directory (default audio_tg_sfix2)")
    a = ap.parse_args()

    global DST
    DST = OUT / (a.dst or "audio_tg_sfix2") if not (a.dst and os.path.isabs(
        a.dst)) else __import__("pathlib").Path(a.dst)
    if a.write:
        DST.mkdir(parents=True, exist_ok=True)

    def run(targets, write, relax):
        tot = Counter()
        before, after, n_files = [], [], 0
        per = {k: ([], []) for k in targets}
        for tgp in sorted(TG.glob("*.TextGrid")):
            if tgp.stem.startswith("rvc_"):
                continue
            d = load_one(tgp)
            if d is None:
                if write:
                    (DST / tgp.name).write_bytes(tgp.read_bytes())
                continue
            txt, rows, xs, xe, moved = walk(d, a.thr, a.max, targets, relax,
                                            a.bridge, a.floor)
            n_files += 1
            tot.update(moved)
            for i, (_s, _e, oa, ob, lab) in enumerate(rows):
                n = lab.strip().upper().rstrip("0123456789")
                if n in targets:
                    before.append((ob - oa) * 1000)
                    after.append((xe[i] - xs[i]) * 1000)
                    per[n][0].append((ob - oa) * 1000)
                    per[n][1].append((xe[i] - xs[i]) * 1000)
            if write:
                (DST / tgp.name).write_text(render(txt, rows, xs, xe),
                                            encoding="utf-8")
        return tot, np.array(before), np.array(after), per, n_files

    tot, b, af, per, n_files = run(TARGET, a.write, a.relax)
    print(f"{n_files} recordings, {len(b):,} /s/ and /z/ phones"
          f"{'' if a.relax else '   [--no-relax: v1 behaviour]'}\n")
    print(f"  boundaries moved forward  {tot['fwd']:,} "
          f"(mean +{tot['fwd_ms'] / max(tot['fwd'], 1):.0f} ms)")
    print(f"  boundaries moved backward {tot['bwd']:,} "
          f"(mean +{tot['bwd_ms'] / max(tot['bwd'], 1):.0f} ms)")
    print(f"  rescued by the file reference   {tot['rescued']:,}")
    print(f"  still skipped, no reference     {tot['skip_no_frication']:,}")
    print(f"  shared gaps split               {tot['gap_split']:,}")
    print(f"  left alone, already >= p25      {tot['already_long']:,}")
    print(f"\n  {'phone':<6s}{'n':>8s}{'median':>9s}{'target':>8s}")
    for k in sorted(per):
        ob, na = np.array(per[k][0]), np.array(per[k][1])
        if not ob.size:
            continue
        print(f"  {k:<6s}{ob.size:8,d}{np.median(ob):5.0f} ->"
              f"{np.median(na):4.0f}{TARGET[k]:8d}")

    tc, cb, ca, cper, _ = run(CONTROL, False, a.relax)
    print("\n  CONTROL -- the same rule over /f/ and /th/, whose short-phone")
    print("  rate already matches jill's. Their medians must not move.")
    for k in sorted(cper):
        ob, na = np.array(cper[k][0]), np.array(cper[k][1])
        if not ob.size:
            continue
        n_mv = int((na - ob > 1.0).sum())
        print(f"  {k:<6s}{ob.size:8,d}{np.median(ob):5.0f} ->"
              f"{np.median(na):4.0f}{CONTROL[k]:8d}   "
              f"moved {n_mv / ob.size:.1%}")
    mv_t = (tot['fwd'] + tot['bwd']) / max(len(b), 1)
    mv_c = (tc['fwd'] + tc['bwd']) / max(len(cb), 1)
    print(f"\n  boundaries touched: s/z {mv_t:.1%}  vs  sh/ch {mv_c:.1%}"
          f"   ({mv_t / max(mv_c, 1e-9):.1f}x)")

    if a.write:
        print(f"\n-> {DST}")
    else:
        print("\nreport only -- re-run with --write")
    return 0


if __name__ == "__main__":
    sys.exit(main())
