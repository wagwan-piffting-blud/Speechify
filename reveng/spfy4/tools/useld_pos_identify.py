"""Identify the useld field holding a unit's START SAMPLE, using live ground truth.

`codsb_hook_addr.py` captured real (start_sample, length_sample) pairs from the
running RealSpeak engine by hooking `FUN_100060f0` at entry. Those starts are
large sparse integers spanning 1 .. 395,132,260, and every one belongs to a unit
that exists in `useld`.

So the encoding can be TESTED rather than guessed: decode a candidate bit-field
over all N units and ask what fraction of the observed starts appear in it.

    correct layout  -> ~100% membership
    wrong layout    -> ~0%; a 29-bit value landing in a 420k-element set by
                       chance has probability 420109 / 2^29 = 0.08%

Four orders of magnitude, so ground truth makes this decisive where the blind
sweeps were not.

## Performance

The first version of this file rebuilt an (N x width) int64 array for each of
~5,000 candidates, single threaded -- about 60 billion element operations. Three
changes make it seconds:

  * **sliding window** -- for LSB-first, v(st+1) = (v(st) >> 1) + bit << (w-1),
    so each new start position is O(N) instead of O(N*w).
  * **widths are free** -- LSB-first v_w = v_max & ((1<<w)-1); MSB-first
    v_w = v_max >> (wmax-w). One slide covers every width.
  * **range prefilter** -- a candidate whose max exceeds the sample count or
    whose min is negative cannot be a position; reject before any set test.

Work is split across processes by start-bit range, each chunk seeding its own
window. Worker count is printed.
"""
import argparse
import concurrent.futures as cf
import json
import os
import struct
import sys
import time
from pathlib import Path

import numpy as np

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DATA = Path(__file__).resolve().parent.parent / "data"
USELD = r"/home/wags/.wine/drive_c/Program Files (x86)/ScanSoft/RealSpeakSolov4/speech/components/data/us_tom_full.dat"
CODSB = r"/home/wags/.wine/drive_c/Program Files (x86)/ScanSoft/RealSpeakSolov4/speech/components/data/vf_tom_full_155mrf22_270_06.dat"
N_OFF = 0x6ed674
RA, RB = 10, 20
FB, FS = 49, 320
NW = 24

_G = {}


def load():
    b = Path(USELD).read_bytes()
    n = struct.unpack_from("<I", b, 0x90 + N_OFF)[0]
    ta = 0x90 + N_OFF + 4
    tb = ta + ((n * RA + 3) & ~3)
    a = np.frombuffer(b[ta:ta + n * RA], np.uint8).reshape(-1, RA).copy()
    c = np.frombuffer(b[tb:tb + n * RB], np.uint8).reshape(-1, RB).copy()
    return n, a, c


def _init(recs, starts, lens, total):
    _G["recs"] = recs
    _G["starts"] = starts
    _G["lens"] = lens
    _G["total"] = total


def _seed(bits, st, w, msb):
    seg = bits[:, st:st + w].astype(np.int64)
    sh = (1 << np.arange(w - 1, -1, -1)) if msb else (1 << np.arange(w))
    return (seg * sh).sum(axis=1)


def _scan(job):
    tag, msb, lo, hi, wmax, wmin, role = job
    arr = _G["recs"][tag]
    bits = np.unpackbits(arr, axis=1, bitorder="big" if msb else "little")
    nb = bits.shape[1]
    hi = min(hi, nb - wmax)
    if lo > hi:
        return []
    truth = _G["starts"] if role == "start" else _G["lens"]
    total = _G["total"]
    out = []
    v = _seed(bits, lo, wmax, msb)
    top = np.int64(1) << wmax
    for st in range(lo, hi + 1):
        if st > lo:
            col = bits[:, st + wmax - 1].astype(np.int64)
            if msb:
                v = ((v << 1) & (top - 1)) + col
            else:
                v = (v >> 1) + (col << (wmax - 1))
        for w in range(wmin, wmax + 1):
            vw = (v >> (wmax - w)) if msb else (v & ((np.int64(1) << w) - 1))
            mx = int(vw.max())
            # a position cannot exceed the sample count; a length cannot
            # exceed the longest observed unit by much
            if role == "start" and not (total * 0.5 < mx <= total):
                continue
            if role == "length" and not (0 < mx < 200000):
                continue
            hit = float(np.isin(truth, vw).mean())
            if hit > 0.20:
                out.append((hit, tag, st, w, bool(msb), role))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pairs", default=str(DATA / "codsb_hook_addr.json"))
    ap.add_argument("--wmin", type=int, default=24)
    ap.add_argument("--wmax", type=int, default=34)
    a = ap.parse_args()

    pairs = json.loads(Path(a.pairs).read_text(encoding="utf-8"))["pairs"]
    starts = np.array(sorted({p[0] for p in pairs}), np.int64)
    lens = np.array(sorted({p[1] for p in pairs}), np.int64)
    n, a10, a20 = load()
    total = ((Path(CODSB).stat().st_size - 41176) // FB) * FS

    print(f"ground truth: {len(starts)} starts "
          f"({int(starts.min()):,}..{int(starts.max()):,}), "
          f"{len(lens)} lengths")
    print(f"useld: {n:,} units   codsb: {total:,} samples")
    nw = min(NW, os.cpu_count() or 8)
    print(f"scanning with {nw} worker processes", flush=True)

    recs = {"r10": a10, "r20": a20}
    jobs = []
    for tag, arr in recs.items():
        nb = arr.shape[1] * 8
        for msb in (False, True):
            step = max(4, (nb // nw) + 1)
            for lo in range(0, nb, step):
                jobs.append((tag, msb, lo, lo + step - 1, a.wmax, a.wmin,
                             "start"))
                jobs.append((tag, msb, lo, lo + step - 1, 20, 10, "length"))

    t0 = time.time()
    res = []
    with cf.ProcessPoolExecutor(max_workers=nw, initializer=_init,
                                initargs=(recs, starts, lens, total)) as ex:
        for r in ex.map(_scan, jobs):
            res.extend(r)
    print(f"  {len(jobs)} chunks in {time.time()-t0:.1f} s\n")

    res.sort(key=lambda t: -t[0])
    print(f"{'hit':>7s}  {'rec':>4s} {'bit':>4s} {'w':>3s} {'order':>5s}  role")
    for hit, tag, st, w, msb, role in res[:20]:
        print(f"{100*hit:>6.1f}%  {tag:>4s} {st:>4d} {w:>3d} "
              f"{'MSB' if msb else 'LSB':>5s}  {role}")
    if not res:
        print("  nothing above 20% -- chance is 0.08%, so this is a real null")

    print("\n" + "=" * 78)
    top = [r for r in res if r[5] == "start" and r[0] > 0.95]
    if top:
        hit, tag, st, w, msb, _ = top[0]
        print(f"⭐ START = {tag} bits [{st}:{st+w}] "
              f"{'MSB' if msb else 'LSB'}-first, {100*hit:.1f}% of ground truth")
        bits = np.unpackbits(recs[tag], axis=1,
                             bitorder="big" if msb else "little")
        v = _seed(bits, st, w, msb)
        np.save(DATA / "unit_start_samples.npy", v)
        srt = np.sort(v)
        d = np.diff(srt)
        print(f"   range {int(v.min()):,}..{int(v.max()):,}  "
              f"distinct {len(np.unique(v)):,}")
        print(f"   sorted gaps mean {d[d>0].mean():.1f} "
              f"median {np.median(d[d>0]):.0f} samples")
        print("   saved -> unit_start_samples.npy")
    else:
        print("No start encoding reaches 95%. Partial hits above are still")
        print("meaningful against a 0.08% chance level -- inspect before")
        print("widening the sweep.")

    DATA.joinpath("useld_pos_identify.json").write_text(
        json.dumps([{"hit": h, "rec": t, "bit": s, "w": w, "msb": m,
                     "role": r} for h, t, s, w, m, r in res[:50]], indent=1),
        encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
