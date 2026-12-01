"""Compare the F0 range of Tom's two recorded inventories.

Speechify's unit DB has f0_start clustered at p25=114 / p50=118 / p75=121 Hz
(whole nonzero range 99-150), which is why unit selection can't realise an
accent: there are no high-F0 units to select. The question this answers is
whether that narrowness is a property of TOM'S VOICE or a property of how the
Speechify DB was built -- because Nuance VE ships ~8.4 h of the same voice
talent.

If VE shows materially more range, then Tom's voice does have the excursions
and Speechify's inventory is the limit; VE then also gives us EMPIRICAL
contour parameters (accent height, declination, final lowering) to feed
f0_contour_shape.py instead of hand-guessed semitones.

NB this is an ANALYSIS use of the VE corpus only -- no audio is ported.

  python f0_range_compare.py [--ve-dir /home/wags/ctmp/ve_tom_corpus]
                             [--vdb-plain /home/wags/ctmp/vdb_plain.bin]
                             [--vdb en-US/tom/tom8.vdb] [--workers 20]
                             [--limit N]
"""
from __future__ import annotations

import argparse
import struct
import sys
import wave
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pyworld as pw
from tqdm import tqdm

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gen_pitchmarks_real import load_vdb, _ulaw_table   # noqa: E402

MIN_DUR_S = 0.30        # ignore fragments for per-utterance contour stats
_PLAIN = None
_ULAW = None


def _init_vdb(path, n):
    global _PLAIN, _ULAW
    _PLAIN = np.memmap(path, dtype=np.uint8, mode="r", shape=(n,))
    _ULAW = _ulaw_table()


def utt_stats(x: np.ndarray, sr: int):
    """(pooled voiced F0, per-utterance contour stats or None)."""
    if x.size < int(0.05 * sr):
        return np.empty(0), None
    x = x.astype(np.float64)
    f0, t = pw.dio(x, sr, f0_floor=55.0, f0_ceil=400.0, frame_period=5.0)
    f0 = pw.stonemask(x, f0, t, sr)

    # Octave cleaning. A raw dio track on ~1 s fragments produces halving and
    # doubling errors (we saw min 45 Hz / max 273 Hz on a male voice), and
    # those land exactly in the tails we are trying to measure -- so without
    # this the "range" comparison is mostly measuring tracker noise.
    v = f0[f0 > 0]
    if v.size >= 10:
        med = float(np.median(v))
        bad = (f0 > 0) & ((f0 > 1.8 * med) | (f0 < 0.55 * med))
        f0 = np.where(bad, 0.0, f0)
    v = f0[f0 > 0]
    if v.size < 10:
        return np.empty(0), None

    st = None
    if x.size / sr >= MIN_DUR_S and v.size >= 20:
        med = float(np.median(v))
        idx = np.where(f0 > 0)[0]
        slope = float(np.polyfit(idx * 0.005, f0[idx], 1)[0])
        # final lowering: last 15% of voiced frames vs the utterance median
        tail = v[int(0.85 * v.size):]
        st = (
            med,
            12.0 * np.log2(float(np.percentile(v, 95)) / med),   # accent height
            12.0 * np.log2(med / float(np.percentile(v, 5))),    # low excursion
            slope,
            12.0 * np.log2(float(np.median(tail)) / med),        # final lowering
            x.size / sr,
        )
    # subsample pooled F0 so memory stays bounded
    return v[::3], st


def _job_ve(path):
    with wave.open(str(path), "rb") as w:
        sr = w.getframerate()
        x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    return utt_stats(x.astype(np.float64) / 32768.0, sr)


def _job_vdb(task):
    off, size = task
    raw = np.asarray(_PLAIN[off:off + size])
    return utt_stats(_ULAW[raw].astype(np.float64) / 32768.0, 8000)


def pct(v, q):
    return float(np.percentile(v, q))


def report(name, pooled, stats):
    if pooled.size == 0:
        print(f"{name}: no voiced frames")
        return
    p = {q: pct(pooled, q) for q in (1, 5, 25, 50, 75, 95, 99)}
    print(f"\n=== {name} ===")
    print(f"  voiced frames pooled : {pooled.size:,}")
    print(f"  F0 Hz  p1={p[1]:.1f}  p5={p[5]:.1f}  p25={p[25]:.1f}  "
          f"p50={p[50]:.1f}  p75={p[75]:.1f}  p95={p[95]:.1f}  p99={p[99]:.1f}")
    print(f"  min={pooled.min():.1f}  max={pooled.max():.1f}")
    print(f"  spread p5-p95 = {12*np.log2(p[95]/p[5]):.2f} st   "
          f"p1-p99 = {12*np.log2(p[99]/p[1]):.2f} st   "
          f"IQR = {12*np.log2(p[75]/p[25]):.2f} st")
    if stats:
        a = np.array(stats, dtype=float)
        print(f"  utterances >= {MIN_DUR_S}s : {len(a):,} "
              f"(mean {a[:,5].mean():.2f}s)")
        for i, lab in ((1, "accent height  p95-median"),
                       (2, "low excursion  median-p5"),
                       (4, "final lowering tail-median")):
            print(f"    {lab:28s}: median {np.median(a[:,i]):+.2f} st  "
                  f"p75 {np.percentile(a[:,i],75):+.2f}  "
                  f"p95 {np.percentile(a[:,i],95):+.2f}")
        print(f"    {'declination':28s}: median "
              f"{np.median(a[:,3]):+.1f} Hz/s")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ve-dir", type=Path, default=Path(r"/home/wags/ctmp/ve_tom_corpus"))
    ap.add_argument("--vdb", type=Path,
                    default=Path(r"/home/wags/Documents/Speechify/en-US/tom/tom8.vdb"))
    ap.add_argument("--vdb-plain", type=Path, default=Path(r"/home/wags/ctmp/vdb_plain.bin"))
    ap.add_argument("--workers", type=int, default=20)
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    # ---- Speechify VDB
    print("scanning Speechify Tom VDB ...")
    buf, data_off, _, recs = load_vdb(args.vdb)
    if not args.vdb_plain.exists() or args.vdb_plain.stat().st_size != len(buf):
        args.vdb_plain.write_bytes(buf)
    tasks = [(data_off + o, s) for o, s in recs.values() if s > 0]
    if args.limit:
        tasks = tasks[:args.limit]
    pooled_a, stats_a = [], []
    with ProcessPoolExecutor(max_workers=args.workers, initializer=_init_vdb,
                             initargs=(str(args.vdb_plain), len(buf))) as ex:
        for v, st in tqdm(ex.map(_job_vdb, tasks, chunksize=16),
                          total=len(tasks), desc="vdb"):
            if v.size:
                pooled_a.append(v)
            if st:
                stats_a.append(st)

    # ---- VE corpus
    print("scanning Nuance VE Tom corpus ...")
    ve = sorted(args.ve_dir.glob("rec_*.wav"))
    if args.limit:
        ve = ve[:args.limit]
    pooled_b, stats_b = [], []
    with ProcessPoolExecutor(max_workers=args.workers) as ex:
        for v, st in tqdm(ex.map(_job_ve, ve, chunksize=32),
                          total=len(ve), desc="ve "):
            if v.size:
                pooled_b.append(v)
            if st:
                stats_b.append(st)

    A = np.concatenate(pooled_a) if pooled_a else np.empty(0)
    B = np.concatenate(pooled_b) if pooled_b else np.empty(0)
    report("Speechify Tom VDB (8 kHz mu-law)", A, stats_a)
    report("Nuance VE Tom corpus (22.05 kHz)", B, stats_b)

    if A.size and B.size:
        print("\n=== verdict ===")
        sa = 12 * np.log2(pct(A, 95) / pct(A, 5))
        sb = 12 * np.log2(pct(B, 95) / pct(B, 5))
        print(f"  p5-p95 spread : Speechify {sa:.2f} st   VE {sb:.2f} st   "
              f"({sb - sa:+.2f} st)")
        print(f"  p95 ceiling   : Speechify {pct(A,95):.1f} Hz   "
              f"VE {pct(B,95):.1f} Hz")
        print(f"  p99 ceiling   : Speechify {pct(A,99):.1f} Hz   "
              f"VE {pct(B,99):.1f} Hz")
    return 0


if __name__ == "__main__":
    sys.exit(main())
