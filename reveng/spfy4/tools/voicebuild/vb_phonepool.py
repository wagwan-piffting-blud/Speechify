#!/usr/bin/env python3
"""Per-phone pool SIZE and DURATION, ours against the vendor's.

"international" comes out "internation-" because the final syllabic /l/ is
60 ms where jill's is 217, chosen from a pool of **2** candidates. That is a
claim about the INVENTORY, not about selection, and this is the instrument
that settles it for any phone: how many units of that class exist, and how
long are they, beside a voice that says the word correctly.

⚠ READ COUNT AND DURATION TOGETHER. A pool can be large and still useless if
every member is 30 ms, and a short median is not damning if the vendor's is
short too. The vendor column is the only thing that makes either number
readable.

⚠ THE UNIT TABLE IS NOT THE POOL. `--dur-floor` and the other gates WITHHOLD
units from the prsl pools without deleting them, so a class can look healthy
here and still offer the DP two candidates. `vb_whyslot.py` prints the pool
size the engine actually saw; if the two disagree, a gate is the reason.

    python vb_phonepool.py --voices jill,donnaslim --phones el,l,ax,ey,ay
    python vb_phonepool.py --voices jill,donnaslim --thin 12
"""
import argparse
import os
import struct
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

import vb_vin as V      # noqa: E402
import vb_listen as L   # noqa: E402
import vb_build1        # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def phone_names(riff):
    """phone_center index -> name. Reuses vb_build1's parser rather than a
    second one: a private copy got the section walk wrong and ran off the end
    of the chunk, and there is no reason for two readers of one format."""
    feat = riff.get(b"feat")
    if not feat:
        return {}
    return {idx: nm for nm, idx in vb_build1.phone_index(feat).items()}


def load(name):
    d = L.VOICES[name]
    riff = V.Riff(V.read_encoded(d / f"{name}.vin"))
    ver, ud = V.unit_version(riff)
    lay = V.UNIT_LAYOUT[ver]
    stride = lay["size"]
    n = len(ud) // stride
    raw = np.frombuffer(ud, dtype=np.uint8, count=n * stride).reshape(n, stride)
    off = dict((f[0], f[1]) for f in V.UNIT_FIELDS[ver])
    pc = raw[:, off["phone_center"]].astype(np.int64)
    dl = (raw[:, off["dur_like"]].astype(np.int64)
          | (raw[:, off["dur_like"] + 1].astype(np.int64) << 8))
    return phone_names(riff), pc, dl


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voices", default="jill,donnaslim")
    ap.add_argument("--phones", default=None,
                    help="comma list; default = every phone, thin ones first")
    ap.add_argument("--thin", type=int, default=0,
                    help="show only phones whose count is under this in the "
                         "LAST voice listed")
    ap.add_argument("--pool", action="store_true",
                    help="also read the prsl chunk and compare the units the "
                         "DP can actually SEE against the whole table — a "
                         "gate that WITHHOLDS shows up only here")
    a = ap.parse_args()

    voices = [s.strip() for s in a.voices.split(",") if s.strip()]
    D = {}
    for v in voices:
        if v not in L.VOICES:
            print(f"{v}: not found")
            return 2
        D[v] = load(v)

    ref = voices[0]
    names = D[ref][0]
    want = ([s.strip() for s in a.phones.split(",") if s.strip()]
            if a.phones else sorted(set(names.values())))

    hdr = f"{'phone':<7s}" + "".join(f"{v:>26s}" for v in voices)
    print(hdr)
    print(f"{'':<7s}" + "".join(f"{'n':>8s}{'med':>6s}{'p10':>6s}{'p90':>6s}"
                                for _ in voices))
    print("-" * len(hdr))
    rows = []
    for ph in want:
        cells, last_n = [], None
        for v in voices:
            nm, pc, dl = D[v]
            idx = [k for k, s in nm.items() if s == ph]
            m = np.isin(pc, idx) if idx else np.zeros(len(pc), bool)
            cnt = int(m.sum())
            last_n = cnt
            if cnt == 0:
                cells.append(f"{0:>8d}{'-':>6s}{'-':>6s}{'-':>6s}")
                continue
            d = dl[m]
            cells.append(f"{cnt:>8,d}{int(np.median(d)):>6d}"
                         f"{int(np.percentile(d, 10)):>6d}"
                         f"{int(np.percentile(d, 90)):>6d}")
        if a.thin and last_n is not None and last_n >= a.thin:
            continue
        rows.append((last_n if last_n is not None else 0,
                     f"{ph:<7s}" + "".join(cells)))
    for _n, line in sorted(rows):
        print(line)
    print("\nn = units of that phone in the unit table (NOT the pool the DP "
          "saw).\nmed/p10/p90 = dur_like, ms.")

    if a.pool:
        import vb_prsl as P
        print("\nTABLE vs PRESELECTION POOL — a gate WITHHOLDS rather than "
              "deletes, so\na class can look healthy above and still offer "
              "the DP nothing long.")
        for v in voices:
            d = L.VOICES[v]
            riff = V.Riff(V.read_encoded(d / f"{v}.vin"))
            blob = riff.get(b"prsl")
            if not blob:
                print(f"  {v}: no prsl chunk")
                continue
            reach = set()
            for _gk, uids in P.decode_prsl(blob):
                reach.update(uids)
            nm, pc, dl = D[v]
            r = np.zeros(len(pc), dtype=bool)
            ok = np.fromiter((u for u in reach if u < len(pc)), dtype=np.int64)
            r[ok] = True
            print(f"\n  {v}: {len(reach):,} units reachable via prsl "
                  f"({100.0 * r.mean():.1f}% of the table)")
            print(f"    {'phone':<7s}{'table n':>9s}{'pool n':>8s}"
                  f"{'table p90':>11s}{'pool p90':>10s}{'pool max':>10s}")
            for ph in want:
                idxs = [k for k, s in nm.items() if s == ph]
                m = np.isin(pc, idxs) if idxs else np.zeros(len(pc), bool)
                if not m.any():
                    continue
                mp = m & r
                t90 = int(np.percentile(dl[m], 90))
                p90 = int(np.percentile(dl[mp], 90)) if mp.any() else 0
                pmx = int(dl[mp].max()) if mp.any() else 0
                print(f"    {ph:<7s}{int(m.sum()):>9,d}{int(mp.sum()):>8,d}"
                      f"{t90:>11d}{p90:>10d}{pmx:>10d}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
