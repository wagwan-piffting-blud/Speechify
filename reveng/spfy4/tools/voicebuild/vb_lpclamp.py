#!/usr/bin/env python3
"""Is any unit unaddressable because local_pos is a u16? The clamp census.

FIXED 2026-08-13, and this is the regression test. `vb_build1` used to write
`"local_pos": min(b0, 0xFFFF)`. Donna's recordings run to 253 seconds, so
everything past 65,535 ms collapsed onto one value and 74,764 units (21.64%)
addressed the SAME audio -- a stutter by construction, and the reason jillrt
was clean: its renders are 1-5 s and cannot reach the limit.

`vb_build1` now SPLITS a recording into <= CHUNK_MS chunks, each with its own
indx entry, so local_pos restarts. The audio is neither touched nor copied;
only the indx gains entries pointing into the same contiguous run.

READING THIS OUTPUT. "PINNED at 0xFFFF" must be 0 -- that is the test.
Over-long ENTRIES are not a failure on their own: a boundary can only be
placed at a unit edge, so a recording whose tail carries audio no unit covers
keeps a long final chunk. What matters is that no unit sits past 65,535 ms
inside its own entry, which is what the pinned count measures.

Nor is the `dur_like reaching past its entry` column a failure -- vendor jill
scores 16.755% on it. It is printed for contrast, not as a test; see the note
beside it.

⚠ The field is not really a u16. The engine reads a u32 at disk +0x06
(`SWIttsUSel.dll` `FUN_08e857a0`); our layout calls +0x06 a u16 and +0x08 a
separate field, but +0x08 is the HIGH HALF. It reads as zero on the shipped
voices only because no vendor recording exceeds 65,535 ms. Writing the full
u32 is the other fix, and it needs `spfy/src/voice/unit_table.c` taught to
read it -- an ENGINE change, so gated on master_spfy_parity.py exiting 0.

    python vb_lpclamp.py --voices jill,donnart
"""
import argparse
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

import vb_vin as V  # noqa: E402
import vb_listen as L  # noqa: E402
from vb_addrcheck import read_indx  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voices", default="jill,donnart")
    a = ap.parse_args()

    # ⚠ EXIT CODE IS THE POINT. `build_voice.ps1` runs this as a gate between
    # the inventory build and the five steps that depend on it, and a gate that
    # always exits 0 is a check that cannot fail.
    bad = 0
    for name in [s.strip() for s in a.voices.split(",") if s.strip()]:
        d = L.VOICES[name]
        vin = V.Riff(V.read_encoded(d / f"{name}.vin"))
        vdb = V.Riff(V.read_encoded(d / f"{name}8.vdb"))
        ver, ud = V.unit_version(vin)
        st = V.UNIT_LAYOUT[ver]["size"]
        n = len(ud) // st
        raw = np.frombuffer(ud, dtype=np.uint8, count=n * st).reshape(n, st)
        off = dict((f[0], f[1]) for f in V.UNIT_FIELDS[ver])
        lp = raw[:, off["local_pos"]].astype(np.int64) \
            | (raw[:, off["local_pos"] + 1].astype(np.int64) << 8)
        hi = raw[:, off["u08"]].astype(np.int64) \
            | (raw[:, off["u08"] + 1].astype(np.int64) << 8)
        fi = raw[:, off["file_idx"]].astype(np.int64) \
            | (raw[:, off["file_idx"] + 1].astype(np.int64) << 8)

        indx = read_indx(vdb)
        starts = np.array([o for o, _ in indx], dtype=np.int64)
        n_rec = len(indx) - 1
        # Recording length in ms (u-law at 8 kHz -> 8 bytes per ms).
        rec_ms = (starts[1:] - starts[:-1]) // 8

        pinned = int(np.sum(lp == 0xFFFF))
        over = int(np.sum(rec_ms > 0xFFFF))
        aff = int(np.sum([rec_ms[f] > 0xFFFF for f in fi if f < n_rec]))
        print(f"\n=== {name} ===  {n:,} units, {n_rec:,} recordings")
        print(f"  recordings longer than 65,535 ms : {over:,} "
              f"({100.0*over/max(n_rec,1):.1f}%)")
        print(f"  longest recording                : "
              f"{rec_ms.max():,} ms")
        print(f"  units with local_pos PINNED at 0xFFFF : {pinned:,} "
              f"({100.0*pinned/max(n,1):.2f}%)")
        print(f"  units living in an over-long recording: {aff:,} "
              f"({100.0*aff/max(n,1):.1f}%)")
        print(f"  high half (u08) non-zero              : "
              f"{int(np.sum(hi != 0)):,}   <- the u32's top 16 bits")
        # ⚠ NOT A FAULT, AND IT WAS BRIEFLY GATED AS ONE. `lp + dur_like`
        # running past the entry's end looks like a unit reaching for audio
        # that is not there, and the engine does clamp it (`nominal > rec_n -
        # off` in decode_unit_samples). But VENDOR JILL SCORES 16.755% ON IT --
        # 31,076 units, overshoot median 752 ms, p99 3,320 ms, max 66,671 ms,
        # and only 1,320 of them are the last unit of their entry. So dur_like
        # on a shipped voice is a duration TARGET the engine bounds, not the
        # unit's stored extent, and this measures nothing about addressing.
        #
        # Kept because the comparison is informative in the other direction:
        # we write dur_like as the true half-phone extent, so ours reads 0.000%
        # where the vendor reads 16.755%. That is a difference in what the
        # field means to each builder, not a defect in either.
        dl = raw[:, off["dur_like"]].astype(np.int64) \
            | (raw[:, off["dur_like"] + 1].astype(np.int64) << 8)
        own = rec_ms[np.clip(fi, 0, n_rec - 1)]
        past = int(np.sum(lp + dl > own))
        print(f"  dur_like reaching past its entry      : {past:,} "
              f"({100.0*past/max(n,1):.3f}%)   (vendor jill: 16.755% -- "
              f"NOT a fault)")
        # Gate on the pinned count alone. It has a measured floor (jill 0 of
        # 185,475) and it has been shown to fire (donnart 74,764, 21.64%).
        bad += pinned

    if bad:
        print(f"\n⛔ {bad:,} units are PINNED at 0xFFFF and play whatever "
              f"audio sits at 65.535 s, wherever they are chosen. Lower "
              f"CHUNK_MS in vb_build1 and rebuild.", file=sys.stderr)
        return 1
    print("\n✅ no unit is pinned; every local_pos is reachable in its entry.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
