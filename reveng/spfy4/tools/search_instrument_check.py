"""Does the VDB searcher FIND a match it is guaranteed to contain?

`probe_scale_channel.py` showed that at 40 ms, with the position known, two
independent LAME 3.92 encodes of the same audio correlate at **0.9926**
(98.7% >= 0.90; floor -0.006). `selfmatch_test.py` measured **0.3129** for that
same comparison when the position had to be found by search. A codec that costs
nothing when the answer is handed over cannot cost 0.68 when it is not.

So this plants a known needle in a haystack and checks whether the searcher
returns it.

    haystack   encoded renders of OTHER text, with encode #1 of the target
               spliced in at a KNOWN offset
    probes     windows of encode #2 of the target -- an independent encode
    truth      NCC at the known true position, integer-aligned, which is
               exactly what the searcher is supposed to return

## The variable that matters: HAYSTACK SIZE

[[reference_vdb_search_topk_fails_silently]] found `topk=24` returning noise and
raised it to 512. That was diagnosed from a monotonicity violation, never
against ground truth, so "512 is enough" was an inference -- and topk is an
ABSOLUTE candidate count. 512 candidates out of a 37-second haystack is a large
fraction of all positions; out of `selfmatch_test.py`'s 40-MINUTE haystack it is
~65x more selective, and the true candidate can fall out of the coarse stage
before the fine stage ever scores it.

So haystack duration is swept alongside topk. The output is the curve the
project actually needs: **how large must topk be for a haystack of this length**.

⚠ Truth is computed at the known position rather than by brute force over every
offset. A rival position elsewhere could only make the searcher look BETTER, and
the finding is that it underperforms, so that direction is safe.
"""
import argparse
import concurrent.futures as cf
import json
import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import avg_recover_test as A                                   # noqa: E402
import office_gap as og                                        # noqa: E402
import selfmatch_test as SM                                    # noqa: E402

DATA = Path(__file__).resolve().parent.parent / "data"
SR, PLEN, HOP = 8000, 320, 160
SIL_RMS = 120.0
NW = 24

TARGET = (
    "The forecast for the Flagstaff listening area, including Williams, "
    "Munns Park, Happy Jack, Heber and Winslow. Today, sunny with highs in "
    "the upper 70s. Northwest winds 10 to 15 miles per hour. Tonight, mostly "
    "clear with lows in the mid 40s. Light and variable winds becoming north "
    "after midnight.")

FILLERS = [
    "Saturday, partly cloudy with a 30 percent chance of showers and "
    "thunderstorms in the afternoon and evening hours across the region.",
    "Sunday, breezy and warmer with highs near 85 degrees and south winds "
    "10 to 20 miles per hour becoming west after sunset.",
    "Monday, a chance of rain in the morning, then gradual clearing during "
    "the afternoon with highs in the middle 70s.",
    "Tuesday, cooler with highs in the lower 60s and north winds 15 to 20 "
    "miles per hour with higher gusts near the mountains.",
    "Wednesday, dry and mild under mostly sunny skies with light and "
    "variable winds throughout the day and into the evening.",
    "A cold front will move through the region this evening bringing gusty "
    "winds, blowing dust and a rapid drop in temperatures.",
    "High pressure will build in behind the front for the remainder of the "
    "week keeping conditions dry and seasonably cool.",
    "Areas of dense fog will develop late tonight and persist into the "
    "morning hours reducing visibility to one quarter mile at times.",
    "Fire weather conditions will be critical across the lower elevations "
    "with relative humidity values falling into the single digits.",
    "Snow levels will fall to 6000 feet by late Saturday night with travel "
    "becoming difficult over the higher mountain passes.",
    "Small craft should exercise caution on area lakes and reservoirs where "
    "winds will produce waves of two to four feet.",
    "A lake wind advisory remains in effect until 8 p.m. this evening for "
    "the northern and central portions of the forecast area.",
]


def local_truth(hay, probes, positions, span=64):
    """Max integer-aligned NCC within +/-span of each probe's KNOWN position.

    Vectorised: the scalar version was len(probes) x (2*span+1) normalise-and-
    dot calls in Python, which dominated the run. A strided view gathers every
    candidate window at once and one einsum scores them.
    """
    sw = np.lib.stride_tricks.sliding_window_view(hay, PLEN)
    offs = np.arange(-span, span + 1)
    idx = np.clip(np.asarray(positions)[:, None] + offs[None, :],
                  0, len(sw) - 1)
    W = sw[idx].astype(np.float32)                   # (nprobe, 2span+1, PLEN)
    W = W - W.mean(axis=2, keepdims=True)
    W /= np.maximum(np.linalg.norm(W, axis=2, keepdims=True), 1e-9)
    P = np.asarray(probes, dtype=np.float32)
    P = P - P.mean(axis=1, keepdims=True)
    P /= np.maximum(np.linalg.norm(P, axis=1, keepdims=True), 1e-9)
    return np.einsum("ijk,ik->ij", W, P).max(axis=1).astype(np.float64)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--windows", type=int, default=200)
    ap.add_argument("--topk", type=str,
                    default="24,128,512,2048,8192,32768")
    ap.add_argument("--minutes", type=str, default="0.5,2,8,20,40")
    ap.add_argument("--decim", type=int, default=4,
                    help="coarse-stage decimation; 1 makes the search EXACT")
    ap.add_argument("--diag", action="store_true",
                    help="report whether the coarse stage even retains the "
                         "true position, which separates a ranking failure "
                         "from a rescoring failure")
    a = ap.parse_args()
    topks = [int(x) for x in a.topk.split(",")]
    mins = [float(x) for x in a.minutes.split(",")]
    rng = np.random.default_rng(3)
    tmp = Path(tempfile.mkdtemp(prefix="sicheck_"))
    print(f"scratch {tmp}\n")

    print(f"rendering 1 target + {len(FILLERS)} fillers, {NW} workers",
          flush=True)

    def rend(it):
        i, t = it
        p = og.render(t, tmp / (f"f{i}.wav" if i >= 0 else "tgt.wav"))
        return i, (A.load_wav(p) if p else None)

    got = {}
    with cf.ThreadPoolExecutor(max_workers=NW) as ex:
        for i, y in ex.map(rend, [(-1, TARGET)]
                           + list(enumerate(FILLERS))):
            got[i] = y
    tgt = got.pop(-1)
    if tgt is None:
        print("render failed")
        return 1
    fills = [got[i] for i in sorted(got) if got[i] is not None]
    print(f"  target {len(tgt)/SR:.2f}s   {len(fills)} filler renders",
          flush=True)

    # two INDEPENDENT encodes of the target: different lead-in (frame grid)
    # and different trailing content (bit reservoir). Encoded in parallel with
    # the haystack fillers -- every one is an independent subprocess.
    pads = {k: int(rng.integers(0, 1600)) for k in range(2 + len(fills))}

    def enc_job(j):
        if j < 2:
            x = np.concatenate([np.zeros(pads[j]), tgt,
                                fills[j % len(fills)]])
            return j, A.chain(x, tmp, f"e{j}")
        i = j - 2
        x = np.concatenate([np.zeros(pads[j]), fills[i]])
        return j, A.chain(x, tmp, f"h{i}")

    print(f"encoding {2 + len(fills)} segments through LAME 3.92, "
          f"{NW} workers", flush=True)
    enc, hfill = [None, None], [None] * len(fills)
    with cf.ThreadPoolExecutor(max_workers=NW) as ex:
        for j, y in ex.map(enc_job, range(2 + len(fills))):
            if j < 2:
                enc[j] = y
            else:
                hfill[j - 2] = y
    if enc[0] is None or enc[1] is None:
        print("encode failed")
        return 1
    hfill = [x for x in hfill if x is not None]
    # trim each encode back to the target region so the needle is just the target
    n0 = A.align(tgt, enc[0], len(tgt))[0]
    n1, v1, _d = A.align(tgt, enc[1], len(tgt))
    print(f"needle {len(n0)/SR:.2f}s   independent-encode NCC vs source "
          f"{v1:.4f}", flush=True)
    print(f"{len(hfill)} encoded filler segments "
          f"({sum(len(x) for x in hfill)/SR/60:.2f} min of material)\n",
          flush=True)

    # probes: windows of encode #2, at known offsets within the needle
    starts = [i for i in range(0, len(n1) - PLEN, HOP)
              if np.sqrt(np.mean(n1[i:i + PLEN] ** 2)) >= SIL_RMS]
    rng.shuffle(starts)
    starts = starts[:a.windows]
    P = np.asarray([n1[i:i + PLEN] for i in starts], dtype=np.float32)

    res = {}
    print(f"{'minutes':>8s}{'topk':>8s}{'median':>9s}{'>=0.90':>9s}"
          f"{'truth':>9s}{'lost':>8s}")
    print("-" * 51)
    for m in mins:
        need = int(m * 60 * SR)
        parts, total = [], 0
        i = 0
        while total < need:
            y = hfill[i % len(hfill)]
            # vary the join so the haystack is not periodic
            cut = int(rng.integers(0, max(1, len(y) // 4)))
            parts.append(y[cut:])
            total += len(y) - cut
            i += 1
        # splice the needle in at a known offset, roughly mid-haystack
        at = len(np.concatenate(parts[:max(1, len(parts) // 2)]))
        hay = np.concatenate([np.concatenate(parts)[:at], n0,
                              np.concatenate(parts)[at:]])
        pos = [at + s for s in starts]
        # ⚠ The searcher sees int16. Compute truth on the SAME array it sees,
        # not on the float64 original -- otherwise a cast difference shows up
        # as "the search lost the match" and sends the diagnosis the wrong way.
        hay16 = np.clip(np.rint(hay), -32768, 32767).astype(np.int16)
        truth = local_truth(hay16.astype(np.float64), P.astype(np.float64),
                            pos)
        s = SM.make_searcher(hay16, decim=a.decim)
        if a.diag:
            cp = s._coarse(P, max(topks))                    # noqa: SLF001
            hit = np.mean([np.any(np.abs(cp[j] * s.decim - pos[j]) <= 64)
                           for j in range(len(pos))])
            print(f"  [diag] decim={s.decim} blocks={len(s.starts)} "
                  f"coarse@{max(topks)} contains the true position for "
                  f"{100*hit:.0f}% of probes", flush=True)
        row = {"minutes": len(hay) / SR / 60,
               "truth": float(np.median(truth)),
               "truth_e90": float(100 * (truth >= 0.90).mean()), "topk": {}}
        for tk in topks:
            v, _p = s.search(P, topk=tk, progress=False)
            v = np.asarray(v, float)
            lost = 100 * (v < truth - 0.05).mean()
            row["topk"][tk] = {"median": float(np.median(v)),
                               "e90": float(100 * (v >= 0.90).mean()),
                               "lost": float(lost)}
            print(f"{len(hay)/SR/60:>8.2f}{tk:>8d}{np.median(v):>9.4f}"
                  f"{100*(v>=0.90).mean():>8.1f}%{np.median(truth):>9.4f}"
                  f"{lost:>7.1f}%", flush=True)
        del s
        res[f"{m}"] = row
        print(flush=True)

    print("=" * 70)
    print("REQUIRED topk BY HAYSTACK LENGTH  (first topk losing <5% of probes)")
    for k, row in res.items():
        ok = [tk for tk in topks if row["topk"][tk]["lost"] < 5.0]
        need = min(ok) if ok else None
        ratio = (row["minutes"] * 60 * SR / HOP)
        print(f"  {row['minutes']:>6.2f} min  (~{ratio/1000:.0f}k positions)  "
              f"-> topk {need if need else '>' + str(max(topks))}")
    print("\n  selfmatch_test.py ran 38-43 min haystacks at topk=512.")

    p = DATA / "search_instrument_check.json"
    p.write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(f"\nwrote {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
