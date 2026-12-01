"""THE GO/NO-GO TEST. Can this instrument read a FOREIGN engine's selection?

Every S4 number so far is unfalsifiable: S4 is lost, so there is no ground
truth for which units it chose, and each probe can only be checked against
another probe. That is why they keep contradicting each other. This file
answers the one version of the question that HAS an exact answer.

    If a different engine picked different units out of OUR pools, and we
    heard it only through S4's channel, could we recover WHICH units?

We can manufacture exactly that engine. `SPFY_UID_OVERRIDE` makes our own
binary emit a chosen, valid unit sequence. So:

    1. render normally            -> pools, and S3's pick per slot
    2. substitute a DIFFERENT pool member in every decidable slot
                                  -> THE GROUND TRUTH
    3. render the substitution, push it through the S4 mp3 channel
    4. locate slots with a DTW map from our ORIGINAL render, exactly as the
       S4 probe must (the target's own positions are not available for S4)
    5. score each slot against the ORIGINAL pools and ask what won

This mirrors the S4 situation in every respect that matters -- foreign
selection, same pools, channel, map-derived positions -- except that here the
answer is known to the unit.

⚠ PRE-REGISTERED, so the result cannot be re-narrated afterwards. On the
realistic condition (channel + DTW map):

    PASS          truth-top1 >= 70% AND truth-top1 > original-top1
    FAIL          truth-top1 <  50%, or it cannot separate the two
    INCONCLUSIVE  in between -- reported as such, no reinterpretation

FAIL means the selection line of attack is dead and every S4 selection figure
is noise. PASS means S4's measured 41.5% is a real disagreement.

    python uid_groundtruth.py            # the test
    python uid_groundtruth.py --limit 300
"""
import argparse
import json
import random
import shutil
import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from spfy4m import core                                     # noqa: E402
from vdb_uid import UidResolver                             # noqa: E402
from uid_gate import VIN, VDB, SR                           # noqa: E402
from uid_closed import (build_rows, dump_records,           # noqa: E402
                        audio_cache, score_pool, WORKERS)
from uid_s4 import (REF_DIR, STEM, sample_map,              # noqa: E402
                    remap_rows, s4_channel)
from uid_listen import write_override, render_override      # noqa: E402


def substitute(rows, seed=11):
    """-> {key: uid} choosing a DIFFERENT pool member for every row.

    Uniform over the rest of the pool rather than "the runner-up by cost":
    a runner-up is by construction the most confusable candidate, which would
    understate the instrument, and the nearest-by-something choice would bake
    in an assumption about how S4 differs.
    """
    rng = random.Random(seed)
    out = {}
    for r in rows:
        alts = [u for u in r["pool"] if u != r["uid"]]
        if alts:
            out[r["key"]] = rng.choice(alts)
    return out


def score(x, rows, cache, pad, mode, truth):
    """-> (n, truth_top1, orig_top1, truth_rank_median)."""
    from concurrent.futures import ThreadPoolExecutor

    def one(r):
        scored = score_pool(x, r, cache, pad, mode)
        if len(scored) < 2:
            return None
        order = [u for u, _v in scored]
        t = truth[r["key"]]
        return (order[0] == t, order[0] == r["uid"],
                order.index(t) + 1 if t in order else len(order) + 1)

    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        res = [d for d in ex.map(one, rows) if d]
    if not res:
        return 0, 0.0, 0.0, 0.0
    a = np.array(res, dtype=float)
    return len(res), a[:, 0].mean(), a[:, 1].mean(), float(np.median(a[:, 2]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=5000)
    ap.add_argument("--pad", type=int, default=80)
    ap.add_argument("--mode", default="core")
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--override", default=None,
                    help="score an EXISTING override file instead of "
                         "generating one. Lets a different recovery method be "
                         "measured on byte-identical material -- notably the "
                         "run-preserving substitution from "
                         "provenance_spike.py, which keeps the run structure "
                         "a real engine would produce. The per-slot scheme "
                         "below destroys it.")
    a = ap.parse_args()

    text = (REF_DIR / f"{STEM}.crs.txt").read_text(encoding="utf-8").strip()
    tmp = Path(tempfile.mkdtemp(prefix="uidgt_"))
    print(f"{WORKERS} workers")

    print("1. rendering normally, capturing pools...")
    cands, picks, emits = dump_records(text, tmp / "base.wav", tmp / "b.jsonl")
    res = UidResolver(VIN, VDB)
    rows, _f, _an = build_rows(cands, picks, emits, res, a.limit)
    cache = audio_cache(res, rows)
    x_base, _ = core.load_audio(tmp / "base.wav", sr=SR)
    print(f"   {len(rows)} decidable slots, "
          f"median pool {int(np.median([len(r['pool']) for r in rows]))}")

    if a.override:
        print(f"2. reading the substitution from {a.override} ...")
        truth = {}
        for line in Path(a.override).read_text(
                encoding="utf-8", errors="replace").splitlines():
            if '"t":"pick"' not in line.replace(" ", ""):
                continue
            d = json.loads(line)
            truth[(int(d["phrase"]), int(d["slot"]))] = int(d["uid"])
        shutil.copy2(a.override, tmp / "ovr.jsonl")
        rows = [r for r in rows if r["key"] in truth]
        # ⚠ This scorer is CLOSED-SET: it ranks a slot's own pool, so a truth
        # that is not in the pool is unreachable by construction and scores 0
        # no matter how good the audio match is. Report the share, because it
        # bounds this method from above and a comparison that hides it is a
        # strawman. (For real S4, 46% of recovered units were in no pool.)
        inp = sum(1 for r in rows if truth[r["key"]] in r["pool"])
        print(f"   {len(rows)} rows; truth is IN POOL for {inp}/{len(rows)} "
              f"({100.0*inp/max(1,len(rows)):.1f}%) -- the ceiling for a "
              f"closed-set scorer")
    else:
        print("2. substituting a different pool member in every slot...")
        truth = substitute(rows, a.seed)
        rows = [r for r in rows if r["key"] in truth]
        write_override(tmp / "ovr.jsonl",
                       [(k[0], k[1], u) for k, u in truth.items()])

    print("3. rendering the substitution + S4 channel...")
    render_override(text, tmp / "ovr.jsonl", tmp / "sub.wav")
    # Its OWN dump: no SPFY_RATE anywhere here, so these positions are real
    # measurements, not out_pos() predictions.
    _c2, _p2, em2 = dump_records(text, tmp / "sub2.wav", tmp / "s.jsonl",
                                 override=tmp / "ovr.jsonl")
    x_sub, _ = core.load_audio(tmp / "sub.wav", sr=SR)
    ch = s4_channel(tmp / "sub.wav", tmp / "subch.wav")
    x_ch, _ = core.load_audio(ch, sr=SR)
    print(f"   base {len(x_base)/SR:.2f}s   substituted {len(x_sub)/SR:.2f}s")

    exact = {k: d["out"] for k, d in em2}
    rows_exact = [dict(r, out=exact[r["key"]]) for r in rows
                  if r["key"] in exact]

    print("4. scoring...\n")
    print(f"  {'condition':44s} {'n':>5} {'TRUTH':>7} {'orig':>7} {'rank':>5}")
    for label, x, rr in (
            ("A ceiling: substituted audio, exact pos", x_sub, rows_exact),
            ("B  + DTW map (no channel)", x_sub,
             remap_rows(rows, sample_map(x_base, x_sub)[0])),
            ("C  + S4 channel  <- THE TEST", x_ch,
             remap_rows(rows, sample_map(x_base, x_ch)[0]))):
        n, t1, o1, rk = score(x, rr, cache, a.pad, a.mode, truth)
        print(f"  {label:44s} {n:5d} {t1:6.1%} {o1:6.1%} {rk:5.0f}")
        if label.startswith("C"):
            verdict(t1, o1)
    return 0


def verdict(t1, o1):
    print()
    if t1 >= 0.70 and t1 > o1:
        print("  ==> PASS. The instrument reads a foreign engine's selection")
        print("      through the S4 channel. S4's measured disagreement is")
        print("      therefore a real difference, not an artefact.")
    elif t1 < 0.50 or t1 <= o1:
        print("  ==> FAIL for THIS method: segment-then-classify over a")
        print("      slot's own pool cannot recover a KNOWN different")
        print("      selection. Every S4 selection number taken this way is")
        print("      noise.")
        print()
        print("  ⚠ SCOPE. An earlier version of this line read 'this line of")
        print("      attack is dead'. That was too broad and is RETRACTED.")
        print("      Searching the VDB directly -- near-duplicate retrieval,")
        print("      no boundary estimation, open-set -- scores 54.3% net on")
        print("      identical material where this scores 28.3%, and is not")
        print("      capped by pool membership at all. See")
        print("      provenance_spike.py and")
        print("      [[reference_provenance_search_breaks_ceiling]].")
    else:
        print("  ==> INCONCLUSIVE (50-70%). Reported as-is, no reinterpreting.")


if __name__ == "__main__":
    sys.exit(main())
