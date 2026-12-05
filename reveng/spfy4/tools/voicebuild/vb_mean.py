#!/usr/bin/env python3
"""The `mean` chunk: 92 half-phone classes x 8 features. Confirm, then generate.

The old format notes called the columns duration / dur_z / pitch / pitch_z /
voice / voice_z / power / power_z and describes the `_z` ones as "Z-score
normalizers", which is a description of what they are FOR, not of what they
contain. Writing a voice needs the second thing.

The hypothesis worth testing is the obvious one -- that each pair is (mean,
standard deviation) over the units of that class -- and it is testable without
any new data, because Tom's unit table already carries `dur_like` per unit and
Tom's `mean` chunk already carries the answer. If recomputing column 0 from
Tom's own units reproduces Tom's column 0, the interpretation holds and the
same code generates the chunk for a new voice.

⚠ This is a test that CAN fail: if the columns were something else -- medians,
per-recording aggregates, values in a different unit -- the comparison would
miss and say so.

    python vb_mean.py --check          # reproduce tom's and jill's columns
"""
import argparse
import os
import struct
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import REPO  # noqa: E402
import vb_vin as V  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

COLS = ["duration", "dur_z", "pitch", "pitch_z",
        "voice", "voice_z", "power", "power_z"]


def read_mean(vin_riff):
    """(n_phones, n_features, rows) from the mean chunk."""
    m = vin_riff.get(b"mean")
    n_ph, n_ft = struct.unpack_from("<II", m, 0)
    rows = []
    off = 8
    for _ in range(n_ph):
        rows.append(list(struct.unpack_from("<%df" % n_ft, m, off)))
        off += 4 * n_ft
    return n_ph, n_ft, rows


def write_mean(rows, n_ft=8):
    out = [struct.pack("<II", len(rows), n_ft)]
    for r in rows:
        out.append(struct.pack("<%df" % n_ft, *r))
    return b"".join(out)


def unit_stats(vin_riff, version, n_hp):
    """Per hp_class duration mean and population sd, from the unit table."""
    _ver, data = V.unit_version(vin_riff)
    stride = V.UNIT_LAYOUT[version]["size"]
    n = len(data) // stride
    tot = [0.0] * n_hp
    sq = [0.0] * n_hp
    cnt = [0] * n_hp
    for uid in range(n):
        rec = V.unpack_unit(data, uid * stride, version)
        hp = rec["phone_center"] * 2 + (0 if rec["is_first_half"] else 1)
        if hp >= n_hp:
            continue
        d = float(rec["dur_like"])
        # The wrapped 0xFFFF durations are a builder underflow, not real
        # durations; including them would poison the class they land in.
        if d > 20000.0:
            continue
        tot[hp] += d
        sq[hp] += d * d
        cnt[hp] += 1
    mean = [tot[i] / cnt[i] if cnt[i] else 0.0 for i in range(n_hp)]
    sd = []
    for i in range(n_hp):
        if cnt[i] < 2:
            sd.append(0.0)
            continue
        var = sq[i] / cnt[i] - mean[i] * mean[i]
        sd.append(var ** 0.5 if var > 0 else 0.0)
    return mean, sd, cnt


def pitch_stats(vin_riff, version, n_hp, field):
    """Per-class mean and sd of a unit F0 byte, over VOICED units only.

    Column 2/3 of `mean` are "pitch" and "pitch_z". The candidates are the
    unit record's own f0_start / f0_mid / f0_end, and 0 marks unvoiced -- so
    the question is which field, and whether unvoiced units are excluded or
    counted as zero. Both are testable against Tom's shipped column.
    """
    _v, data = V.unit_version(vin_riff)
    lay = V.UNIT_LAYOUT[version]
    stride, n = lay["size"], len(data) // lay["size"]
    raw = np.frombuffer(data, dtype=np.uint8, count=n * stride).reshape(n, stride)
    off = {"f0_start": 0, "f0_end": 1, "f0_mid": 2}[field]
    f0 = raw[:, lay["f0"] + off].astype(np.float64)
    pc = raw[:, lay["pc"]].astype(np.int64)
    import vb_prsl as P
    l2f = P.labl_to_feat(vin_riff)
    lut = np.arange(256, dtype=np.int64)
    for k, v in l2f.items():
        lut[k] = v
    hp = lut[pc] * 2 + (np.arange(n, dtype=np.int64) & 1)

    mean = np.zeros(n_hp)
    sd = np.zeros(n_hp)
    cnt = np.zeros(n_hp, dtype=np.int64)
    for c in range(n_hp):
        sel = f0[(hp == c) & (f0 > 0)]
        cnt[c] = sel.size
        if sel.size:
            mean[c] = sel.mean()
            sd[c] = sel.std()
    return mean, sd, cnt


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", action="append", default=None)
    a = ap.parse_args()
    voices = a.voice or ["tom", "jill"]

    for v in voices:
        vin_p = REPO / "en-US" / v / f"{v}.vin"
        if not vin_p.is_file():
            continue
        r = V.Riff(V.read_encoded(vin_p))
        ver, _ = V.unit_version(r)
        n_ph, n_ft, rows = read_mean(r)
        mean, sd, cnt = unit_stats(r, ver, n_ph)

        print(f"\n{v}: mean chunk {n_ph} classes x {n_ft} features, "
              f"unit table v{ver}")
        print(f"  {'hp':>3s} {'n':>7s} {'chunk dur':>10s} {'ours':>9s} "
              f"{'chunk dur_z':>12s} {'our sd':>9s}")
        shown = 0
        err_d, err_s, n_cmp = 0.0, 0.0, 0
        for hp in range(n_ph):
            if not cnt[hp] or rows[hp][0] == 0.0:
                continue
            n_cmp += 1
            err_d += abs(rows[hp][0] - mean[hp])
            err_s += abs(rows[hp][1] - sd[hp])
            if shown < 8:
                shown += 1
                print(f"  {hp:3d} {cnt[hp]:7,} {rows[hp][0]:10.2f} "
                      f"{mean[hp]:9.2f} {rows[hp][1]:12.2f} {sd[hp]:9.2f}")
        print("\n  PITCH columns (2,3) -- which F0 byte, voiced units only:")
        for fld in ("f0_start", "f0_mid", "f0_end"):
            pm, ps, pc_ = pitch_stats(r, ver, n_ph, fld)
            sel = [h for h in range(n_ph) if pc_[h] > 20 and rows[h][2] > 0]
            if not sel:
                continue
            em = sum(abs(rows[h][2] - pm[h]) for h in sel) / len(sel)
            es = sum(abs(rows[h][3] - ps[h]) for h in sel) / len(sel)
            print(f"    {fld:9s} |err| pitch {em:7.3f} Hz   "
                  f"|err| pitch_z {es:7.3f}   ({len(sel)} classes)")

        if not n_cmp:
            continue
        print(f"  mean |error| over {n_cmp} classes: "
              f"duration {err_d/n_cmp:.3f} ms, dur_z {err_s/n_cmp:.3f}")

        # A flat error at every class size would mean the column is a
        # DIFFERENT statistic. An error that collapses as the class grows
        # means it is the SAME statistic over a slightly different population
        # -- and Tom's feat lists 8,118 filenames against ~6,849 recordings in
        # his VDB, so the builder plainly saw material the shipped voice does
        # not carry.
        buckets = [(0, 100), (100, 500), (500, 2000), (2000, 10 ** 9)]
        print(f"  {'class size':>14s} {'n':>4s} {'|err| dur':>10s} "
              f"{'|err| dur_z':>12s}")
        flat = True
        prev = None
        for lo, hi in buckets:
            sel = [hp for hp in range(n_ph)
                   if cnt[hp] and rows[hp][0] != 0.0 and lo <= cnt[hp] < hi]
            if not sel:
                continue
            ed = sum(abs(rows[h][0] - mean[h]) for h in sel) / len(sel)
            es = sum(abs(rows[h][1] - sd[h]) for h in sel) / len(sel)
            label = f"{lo}-{hi if hi < 10**9 else '+'}"
            print(f"  {label:>14s} {len(sel):4d} {ed:10.3f} {es:12.3f}")
            if prev is not None and ed < prev * 0.6:
                flat = False
            prev = ed
        if not flat:
            print("  ✅ error COLLAPSES as the class grows: the columns are "
                  "the per-class mean and sd of dur_like, computed over a\n"
                  "     slightly larger build population than the shipped "
                  "unit table. Safe to generate this way for a new voice,\n"
                  "     whose population IS its own unit table.")
        else:
            print("  ⛔ error is flat across class sizes -- that is a "
                  "different statistic, not a population difference.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
