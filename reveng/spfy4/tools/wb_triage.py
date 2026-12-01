"""Triage the Wayback haul into a usable Tom corpus.

Ear-verification of 16 blind samples found the raw haul is NOT a Tom corpus:

    ~31%  is DONNA, a different speaker whose voice data we do not have
    ~25%  is not synthesis at all -- human PSAs, briefings, pager tones
      1   was a CRS error message ("this audio product is currently
          not available"), 3.5 s long

Using it unfiltered would put a different speaker into ~a third of every
"S4 Tom" measurement, and no downstream metric would notice -- the same shape
of failure as the CRS-header incident, which also passed every metric.

TWO FILTERS, AND THE LIMIT OF EACH
----------------------------------
1. FORMAT. Every routine CRS-tree file in the labelled set is 16 kHz mono
   24 kbps MP3, and every non-synthesis file had some other format (10/10).
   It is a property of the CRS web-publishing pipeline, not of the speech.
   ⚠ It also EXCLUDES real synthesis published outside that tree -- the
   sample_09 control is Tom at 44.1 kHz because it came from a storm-survey
   page. This filter buys precision at the cost of recall, deliberately.

2. F0. Tom is male (median ~100-120 Hz), Donna female (~180-220 Hz), so the
   speakers separate on median voiced F0 with a wide margin.
   ⚠ F0 CANNOT separate Tom from a male HUMAN voice -- sample_06 is a human
   briefing that would sit in Tom's range. That is precisely why the format
   filter runs FIRST rather than instead.

Neither filter is assumed to work: `--validate` scores both against the 16
user-labelled samples and prints the confusion matrix. A classifier that
cannot be shown to fail on known data has no business running at scale
([[feedback_test_must_be_able_to_fail]]).

    python wb_triage.py --validate      # score against the ear labels FIRST
    python wb_triage.py --all           # classify the whole haul
"""
import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from spfy4m import core                                     # noqa: E402
from spfy4m.parallel import pmap_proc, default_workers      # noqa: E402
from wb_harvest import DATA, OUT_ROOT                       # noqa: E402

LABELS = DATA / "wb_voice_labels.json"
OUT_JSON = DATA / "wb_triage.json"

# The CRS web-publishing signature, measured on the labelled set.
CRS_SR, CRS_CH, CRS_KBPS = 16000, 1, (20, 32)
# Midpoint of a wide, empirically checked gap -- printed by --validate so it
# can be re-tuned against real numbers rather than guessed at again.
F0_SPLIT = 150.0
MIN_SECS = 10.0            # CRS error messages are a few seconds long


def classify(path):
    """Top-level so it is picklable: pyworld is GIL-bound, needs processes."""
    p = Path(path)
    # Format probing lives in spfy4m.core -- it was duplicated here and in
    # wb_fmt.py, which is exactly what the instrument-library rule forbids
    # ([[reference_spfy4m_instrument_library]]). The shared version is
    # selftested, including the case where ffprobe emits valid empty JSON for
    # an unreadable file and the zeros look like measurements.
    info = core.audio_format(p)
    rec = {"path": str(p), "name": p.name, **info}
    if not info or info.get("secs", 0) <= 0:
        return {**rec, "klass": "unreadable", "f0": None}
    if info["secs"] < MIN_SECS:
        return {**rec, "klass": "too_short", "f0": None}

    in_tree = (info["sr"] == CRS_SR and info["ch"] == CRS_CH
               and CRS_KBPS[0] <= info["kbps"] <= CRS_KBPS[1])
    try:
        x, sr = core.load_audio(p)
        f0, _t = core.f0_track(x, sr)
        v = f0[f0 > 0]
        med = float(np.median(v)) if v.size >= 20 else None
    except Exception as e:                                  # noqa: BLE001
        return {**rec, "klass": "f0_failed", "f0": None, "err": str(e)[:80]}

    rec["f0"] = None if med is None else round(med, 1)
    rec["in_tree"] = in_tree
    if med is None:
        rec["klass"] = "no_voiced_frames"
    elif not in_tree:
        # Outside the CRS tree we cannot tell synthesis from a human, so we
        # decline to guess rather than mislabel it.
        rec["klass"] = "outside_crs_tree"
    else:
        rec["klass"] = "tom" if med < F0_SPLIT else "donna"
    return rec


def validate():
    lab = json.loads(LABELS.read_text(encoding="utf-8"))["labels"]
    d = Path(r"/home/wags/ctmp/spfy_listen_wayback")
    rows = []
    for e in lab:
        p = d / e["file"]
        if not p.exists():
            print(f"  (skip {e['file']}: no file)")
            continue
        rows.append((e, classify(p)))

    print(f"\n{'file':16s} {'truth':7s} {'usable':6s} {'f0':>7s} {'tree':5s} "
          f"{'predicted':16s}")
    print("-" * 62)
    for e, r in rows:
        print(f"{e['file']:16s} {str(e['voice']):7s} {str(e['usable']):6s} "
              f"{str(r.get('f0')):>7s} {str(r.get('in_tree')):5s} "
              f"{r['klass']:16s}")

    # Does the format filter actually separate synthesis from everything else?
    print("\nFORMAT FILTER (in CRS tree) vs 'is it synthesis at all'")
    tp = sum(1 for e, r in rows
             if r.get("in_tree") and e["voice"] in ("tom", "donna"))
    fp = sum(1 for e, r in rows
             if r.get("in_tree") and e["voice"] in ("human", "none"))
    fn = sum(1 for e, r in rows
             if not r.get("in_tree") and e["voice"] in ("tom", "donna"))
    tn = sum(1 for e, r in rows
             if not r.get("in_tree") and e["voice"] in ("human", "none"))
    print(f"  synthesis kept   {tp:3d}    non-synthesis wrongly kept {fp:3d}")
    print(f"  synthesis lost   {fn:3d}    non-synthesis excluded     {tn:3d}")
    if fp:
        print("  ⚠ a non-synthesis file passed the format filter")

    # Does F0 separate Tom from Donna, and with how much margin?
    toms = [r["f0"] for e, r in rows if e["voice"] == "tom" and r.get("f0")]
    dons = [r["f0"] for e, r in rows if e["voice"] == "donna" and r.get("f0")]
    hums = [r["f0"] for e, r in rows if e["voice"] == "human" and r.get("f0")]
    print("\nF0 SEPARATION (median voiced F0, Hz)")
    for nm, vals in (("tom", toms), ("donna", dons), ("human", hums)):
        if vals:
            print(f"  {nm:6s} n={len(vals):2d}  "
                  f"min {min(vals):6.1f}  max {max(vals):6.1f}")
    if toms and dons:
        gap = min(dons) - max(toms)
        print(f"  margin between highest Tom and lowest Donna: {gap:+.1f} Hz")
        print(f"  threshold in use: {F0_SPLIT} Hz"
              + ("  OK" if gap > 0 else "  ⚠ CLASSES OVERLAP -- unusable"))
    if hums and toms:
        print(f"  ⚠ human voices span {min(hums):.0f}-{max(hums):.0f} Hz; "
              f"F0 alone cannot exclude them -- the format filter must")

    ok = sum(1 for e, r in rows
             if e["voice"] in ("tom", "donna") and r["klass"] == e["voice"])
    n = sum(1 for e, _r in rows if e["voice"] in ("tom", "donna"))
    print(f"\nVOICE ACCURACY on synthesised files: {ok}/{n}")
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--validate", action="store_true")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--workers", type=int, default=0)
    a = ap.parse_args()

    if a.validate or not a.all:
        validate()
        if not a.all:
            return 0

    files = [str(p) for p in OUT_ROOT.rglob("*") if p.is_file()]
    # pyworld is GIL-bound: THREADS GIVE IT NO PARALLELISM AT ALL. This must
    # be a ProcessPool. Printing the worker count so the claim is verifiable
    # rather than assumed -- a single-worker run is ~20x slower here.
    nw = a.workers or default_workers()
    print(f"\nclassifying {len(files)} files with {nw} PROCESSES "
          f"(pyworld is GIL-bound; threads would not help)")
    t0 = time.time()
    res = pmap_proc(classify, files, workers=nw, desc="triage", unit="file")
    print(f"triage took {time.time()-t0:.0f}s "
          f"({len(files)/max(time.time()-t0, 1e-9):.1f} files/s)")
    res = [r for r in res if isinstance(r, dict)]
    OUT_JSON.write_text(json.dumps(res, indent=1))

    print("\nCLASS")
    for k, v in Counter(r["klass"] for r in res).most_common():
        print(f"  {k:20s} {v}")
    toms = [r for r in res if r["klass"] == "tom"]
    print(f"\nusable Tom files: {len(toms)}")
    by_office = Counter(Path(r["path"]).parent.name for r in toms)
    for o, n in by_office.most_common(20):
        print(f"  {o}  {n}")
    print(f"\nwrote {OUT_JSON}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
