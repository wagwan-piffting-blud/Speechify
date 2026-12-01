"""CLOSED-SET unit identification — smoke test on our own render.

THE QUESTION (user's framing): for a given half-phone, is the audio better
explained by the unit 3.0.5 picked, or by a DIFFERENT candidate from that
slot's pool? Open-set recovery searches ~170k units; this searches ~27.

    open-set chance   1/169579
    closed-set chance ~1/27        (median pool size, measured)

SMOKE TEST FIRST, NO S4 AUDIO. Score each slot's audio from OUR OWN render
against ONLY that slot's candidates and check the picked unit wins. If it
does not win on audio we generated ourselves, it will never win on S4's.

WHERE THE AUDIO IS — THIS USED TO BE THE WHOLE PROBLEM
-----------------------------------------------------
The first version located each slot with `cum` from SPFY_TRACE_UNITS, a
running sum of NOMINAL unit lengths. Real output is shorter: every ALIGNED
join hands eff_ola samples to the crossfade, so the error accumulates
monotonically — 126 ms over 11 s, which reads as a linear ~1% "drift". It was
worked around with a +/-1600-sample window, which is a confession, not a fix:
a window that wide invites a wrong candidate to win on a lucky shift.

It is not a drift MODEL problem. `sink->n_samples_written` at push time IS the
output offset, so the engine's `emit` record replaces the estimate with a
readout ([[reference_uid_recovery_gate]]). Nothing here fits or emulates
WSOLA.

Exact at run boundaries; approximate WITHIN a run of consecutive UIDs, which
goes out as one push and is subdivided by local_pos. `--split` reports those
two populations separately so the residual error has somewhere to show.

⚠ NCC against a render is NOT a clean 1.0 even for the correct unit: the
concatenator blends ~80 samples per join, measured at 0.775 median. That is
fine here -- we need the correct unit to score HIGHER than its rivals, not to
score 1.0.

    python uid_closed.py                     # headline, clean + MP3
    python uid_closed.py --sweep             # window / probe-mode sweep
    python uid_closed.py --null --limit 120  # permutation null (the gate)
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from spfy4m import core                                     # noqa: E402
from vdb_uid import UidResolver, best_shift_ncc             # noqa: E402
from uid_gate import (TEXT, VIN, VDB, VCF, EXE, SR,          # noqa: E402
                      render_with_trace, to_channel)

WORKERS = min(24, (os.cpu_count() or 8))
OLA = 80                    # samples the concatenator blends at each join


def dump_records(text, out_wav, path, override=None):
    """Run the engine with the UID harness on; -> (cands, picks, emits).

    `emits` is a list because a slot appears at most once but skipped slots
    appear not at all -- a dict keyed by slot would silently hide that.

    `override` forces a chosen unit sequence (`SPFY_UID_OVERRIDE`) while still
    dumping, so a substituted render can report its OWN emit positions --
    needed by `uid_groundtruth.py` to score against exact truth.
    """
    env = dict(os.environ)
    env["SPFY_UID_DUMP"] = str(path)
    if override:
        env["SPFY_UID_OVERRIDE"] = str(override)
    subprocess.run([str(EXE), str(VIN), str(VDB), str(VCF), text,
                    str(out_wav)], capture_output=True, text=True,
                   env=env, check=False)
    cands, picks, emits = {}, {}, []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        d = json.loads(line)
        k = (d["phrase"], d["slot"])
        if d["t"] == "cands":
            cands[k] = d["uids"]
        elif d["t"] == "pick":
            picks[k] = d["uid"]
        else:
            emits.append((k, d))
    return cands, picks, emits


def build_rows(cands, picks, emits, res, limit):
    """-> [{key, uid, pool, out, nom, run, k}] for slots that can be decided.

    Dropped, with the reason kept visible in the caller's counters:
      - no candidate record, or a pool of 1 (a forced slot decides nothing)
      - pick != emit uid (an anchor-expanded slot: the UID written was never
        in this half-phone's own pool, so its pool is the wrong search set --
        see uid_dump_check.py)
      - unresolvable span
    """
    rows, forced, anchor = [], 0, 0
    for k, d in emits:
        pool = cands.get(k)
        if not pool or len(pool) < 2:
            forced += 1
            continue
        uid = d["uid"]
        if picks.get(k) != uid or uid not in pool:
            anchor += 1
            continue
        sp = res.span(uid)
        if sp is None:
            continue
        rows.append({"key": k, "uid": uid, "pool": pool, "out": d["out"],
                     "nom": sp[1], "run": d["run"], "k": d["k"]})
        if len(rows) >= limit:
            break
    return rows, forced, anchor


def probe_of(x, row, pad, mode):
    """The audio this slot is claimed to occupy.

    mode='span' : the unit's whole span, padded to leave the shift search
                  somewhere to go.
    mode='core' : the same minus one OLA width at each end, so the blended
                  join samples -- which belong to BOTH neighbours -- are not
                  part of what the candidates are asked to explain.

    ⚠ `core` MUST be paired with the same trim on the candidate side (see
    `trim_of`). Trimming only the probe shortens it to the candidate's own
    length, which leaves the shift search exactly one position to choose
    from; that is what made an earlier `core` column collapse to 65% at
    small pads and read as "edges carry the information after all".
    """
    a, n = row["out"], row["nom"]
    t = trim_of(row, mode)
    a, n = a + t, n - 2 * t
    lo = max(0, a - pad)
    hi = min(len(x), a + n + pad)
    return np.asarray(x[lo:hi], np.float32)


def trim_of(row, mode):
    """Samples to drop from each end, probe and candidate alike. Zero unless
    `core` is asked for and the unit is long enough to survive it."""
    return OLA if (mode == "core" and row["nom"] > 4 * OLA) else 0


def score_pool(x, row, cache, pad, mode):
    """-> [(uid, ncc)] best first, with EQUAL SHIFT MULTIPLICITY per candidate.

    ⚠ THE BUG THIS EXISTS TO FIX, AND IT WAS SILENTLY DECIDING THE ANSWER.
    Scoring every candidate against ONE fixed probe gives each of them
    `len(probe) - len(a) + 1` shift positions to choose its best NCC from. A
    SHORT candidate therefore gets many more chances at a lucky alignment than
    a long one -- a plain multiple-comparisons bias, in favour of short units.

    It was not theoretical. Substituting the recovered winners made the render
    3.5 s SHORTER while S4 is 4.8 s LONGER, and the independent VAD split says
    S4's speech runs 1.081x longer. The recovery was systematically picking
    short units because short units win NCC contests.

    So cut the probe PER CANDIDATE: `len(a) + 2*pad` samples around the slot's
    mapped start. Every candidate then gets exactly the same number of shifts
    and competes on fit alone.
    """
    t = trim_of(row, mode)
    a0 = row["out"] + t
    out = []
    for u in row["pool"]:
        a = cache.get(u)
        if a is None:
            continue
        if t:
            a = a[t:len(a) - t]
        if len(a) < 128:
            continue
        lo = max(0, a0 - pad)
        hi = min(len(x), a0 + len(a) + pad)
        if hi - lo < len(a):
            continue
        out.append((u, best_shift_ncc(a, np.asarray(x[lo:hi],
                                                    np.float32))[0]))
    out.sort(key=lambda kv: -kv[1])
    return out


def rank_of(x, row, cache, pad, mode):
    """Rank of the slot's picked uid among its pool (1 = best)."""
    scored = score_pool(x, row, cache, pad, mode)
    if len(scored) < 2:
        return None, len(scored)
    order = [u for u, _v in scored]
    uid = row["uid"]
    return (order.index(uid) + 1 if uid in order else None), len(scored)


def audio_cache(res, rows):
    """Every candidate's samples, decoded once. Pools overlap heavily."""
    need = {u for r in rows for u in r["pool"]}
    return {u: res.audio(u) for u in need}


def measure(x, rows, res, cache, pad, mode, label=None, split=False):
    """-> (top1, median rank, chance, n). Threaded: correlate releases the
    GIL, so this is a real speedup on a 24-thread box."""
    def one(r):
        return rank_of(x, r, cache, pad, mode)
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        out = list(ex.map(one, rows))

    ranks, chance, heads, tails = [], [], [], []
    for r, (rk, n) in zip(rows, out):
        if rk is None or n < 2:
            continue
        ranks.append(rk)
        chance.append(1.0 / n)
        (heads if r["k"] == 0 else tails).append(rk)
    if not ranks:
        return 0.0, -1, 0.0, 0
    top1 = float(np.mean(np.asarray(ranks) == 1))
    med = int(np.median(ranks))
    ch = float(np.mean(chance))
    if label:
        print(f"  {label:34s} n={len(ranks):3d}  top1={top1:6.1%}  "
              f"median rank={med:2d}  chance={ch:5.1%}")
        if split and heads and tails:
            # ⚠ READ THIS SPLIT THE RIGHT WAY ROUND. Run heads have the
            # EXACT position (the push offset) and intra-run slots only an
            # interpolated one, yet heads score WORSE. Position is therefore
            # no longer the limit: a run head is the unit immediately after a
            # join, so its leading samples were crossfaded with the previous
            # unit's tail, while units inside a run are emitted verbatim.
            # What remains is join contamination, not misalignment.
            h = float(np.mean(np.asarray(heads) == 1))
            t = float(np.mean(np.asarray(tails) == 1))
            print(f"    {'run head (after a join)':32s} "
                  f"n={len(heads):3d}  top1={h:6.1%}")
            print(f"    {'inside a run (verbatim)':32s} "
                  f"n={len(tails):3d}  top1={t:6.1%}")
    return top1, med, ch, len(ranks)


# ---------------------------------------------------------------------
# The permutation null
# ---------------------------------------------------------------------
def rank_matrix(x, rows, res, cache, pad, mode):
    """R[i][j] = rank of slot i's picked uid when slot i's POOL is scored
    against slot j's PROBE.

    Computed once so a null needs no rescoring. The diagonal is the real
    measurement; off-diagonal entries are what the same pool says about
    unrelated audio.
    """
    n = len(rows)
    R = np.full((n, n), np.nan)

    def row_i(i):
        r = rows[i]
        out = []
        for j in range(n):
            # Slot i's POOL against slot j's POSITION. Per-candidate windows
            # as in score_pool, so the equal-multiplicity rule holds here too.
            probe_row = dict(r)
            probe_row["out"] = rows[j]["out"]
            probe_row["nom"] = rows[j]["nom"]
            rk, cnt = rank_of(x, {**probe_row, "pool": r["pool"],
                                  "uid": r["uid"]}, cache, pad, mode)
            out.append(rk if (rk is not None and cnt >= 2) else np.nan)
        return i, out

    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        for i, vals in ex.map(row_i, range(n)):
            R[i, :] = vals
    return R


def top1_hits(R):
    """Rank matrix -> the 1/0/NaN hit matrix `core.matched_rate_null` wants.

    The null itself lives in spfy4m, not here: it is a general primitive with
    its own selftest (including a row-biased negative control that analytic
    chance cannot fail), and this project's rule is one tested implementation
    of a measurement, never a one-off ([[reference_spfy4m_instrument_library]]).
    """
    H = np.where(np.isnan(R), np.nan, (R == 1).astype(float))
    return H


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=200)
    # pad 80 / core won the sweep at 95.1% through MP3. pad 40 collapses to
    # ~68% in BOTH modes: 2*pad is the shift search range, and below ~10 ms
    # of room the correct candidate can no longer be lined up. That floor is
    # a property of the search, not of the audio.
    ap.add_argument("--pad", type=int, default=80)
    ap.add_argument("--mode", default="core", choices=("span", "core"))
    ap.add_argument("--sweep", action="store_true")
    ap.add_argument("--null", action="store_true")
    ap.add_argument("--perm", type=int, default=5000)
    a = ap.parse_args()

    print(f"{WORKERS} workers")
    tmp = Path(tempfile.mkdtemp(prefix="uidclosed_"))
    jl, clean = tmp / "uid.jsonl", tmp / "clean.wav"
    cands, picks, emits = dump_records(TEXT, clean, jl)
    print(f"{len(cands)} cand records, {len(picks)} picks, "
          f"{len(emits)} emitted slots")
    sizes = sorted(len(v) for v in cands.values())
    print(f"pool sizes: median {sizes[len(sizes)//2]}, max {sizes[-1]}")

    res = UidResolver(VIN, VDB)
    rows, forced, anchor = build_rows(cands, picks, emits, res, a.limit)
    print(f"{len(rows)} decidable slots  "
          f"(dropped: {forced} forced/no-pool, {anchor} anchor-expanded)")
    if not rows:
        print("nothing to decide")
        return 1

    x_clean, _sr = core.load_audio(clean, sr=SR)
    ch = to_channel(clean, tmp / "chan.wav")
    x_chan, _sr = core.load_audio(ch, sr=SR)
    cache = audio_cache(res, rows)
    print(f"{len(cache)} distinct candidate units decoded\n")

    # WHAT THE READOUT BOUGHT. SPFY_TRACE_UNITS emits one line per PUSH, and
    # a push is exactly one run, so its lines pair in order with the emit
    # records at k==0 -- and only with those. Pairing against all 282 slots
    # would compare a per-push sum to a per-slot list and invent a 28% error.
    _x, units = render_with_trace(TEXT, tmp / "nom.wav")
    heads = [r for r in rows if r["k"] == 0]
    if units and heads:
        m = min(len(units), len(heads))
        d = np.array([heads[i]["out"] - units[i]["cum"] for i in range(m)])
        print(f"engine `out` minus nominal `cum`, over {m} pushes: "
              f"{d[0]:+d} -> {d[-1]:+d} samples "
              f"({d[-1]/SR*1000:.0f} ms of accumulated crossfade loss)")

    print("CLOSED-SET TOP-1 (does the picked unit beat its own pool?)")
    measure(x_clean, rows, res, cache, a.pad, a.mode,
            "clean render", split=True)
    measure(x_chan, rows, res, cache, a.pad, a.mode,
            "MP3 24kbps (real channel)", split=True)

    if a.sweep:
        print("\nWINDOW / PROBE-MODE SWEEP over MP3")
        print(f"  {'pad':>6s}  {'span':>10s}  {'core':>10s}")
        for pad in (1600, 800, 400, 160, 80, 40):
            s, _m, _c, _n = measure(x_chan, rows, res, cache, pad, "span")
            c, _m, _c2, _n = measure(x_chan, rows, res, cache, pad, "core")
            print(f"  {pad:6d}  {s:9.1%}  {c:9.1%}")
        print("  -> 1600 was the drift workaround; if a tight pad now wins,")
        print("     the engine readout has replaced the estimate.")

    if a.null:
        print(f"\nPERMUTATION NULL ({a.perm} shuffles) — MP3, "
              f"pad {a.pad}, mode {a.mode}")
        R = rank_matrix(x_chan, rows, res, cache, a.pad, a.mode)
        r = core.matched_rate_null(top1_hits(R), a.perm)
        print(f"  real top-1        {r['real']:6.1%}   (n={r['n']})")
        print(f"  shuffled pairing  {r['null_mean']:6.1%}  "
              f"99th pct {r['null_hi']:6.1%}")
        print(f"  p = {r['p']:.4f}")
        print("  A null this far below the real rate means the audio, not a")
        print("  per-unit bias, is what selects the unit.")

    print("\n  top1 >> chance  => the approach is sound and S4 can be tested")
    print("  top1 ~  chance  => audio cannot separate pool members at all")
    return 0


if __name__ == "__main__":
    sys.exit(main())
