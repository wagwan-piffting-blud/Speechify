"""Shortlist-and-confirm decode of what lies BETWEEN confirmed runs (short runs, joins, stretches the selector got
wrong): the part of a clip the run labeller cannot reach.
  anchors     the clip's confirmed selector runs (run_label2.py rows, z >= 3, thinned to a non-overlapping set); each
              is forced once, which gives its units' start times and the station speed
  shortlist   for every half-phone of a gap, the selector's own candidate list (SPFY_S215_DUMP_CANDS: ~300-500 units,
              holds 2.1.5's unit ~95% of the time) - NOT its first choice
  confirm     the gap is decoded with the two anchor units on each side fixed at their found starts, expected starts
              inside stretched to fit between them, a small search window, and NO bonus for staying in a recording
              (the audio alone decides; the staying bonus was what made the earlier shortlist test confirm anything)
  -> per gap half-phone the unit picked and its margin over the best path with any other unit there (the tracker's
     own confidence). hidden_unit_test.py: one hidden unit, 487 candidates: right 61%; margin >= 1: 42% kept, 89% right;
     margin >= 2: 21% kept, 100% right.
OUT_DIR/<stem>.json {"n_slots", "anchors": [[slot0, unit0, n]], "gap": {slot: [unit, margin, selector's unit]}}
  S215_VD=VOICE MTCUF_DATA=... MTCUF_WAYBACK=CLIPS MTCUF_MODE=frame [RUN_SHIFT_MS=-36] python gap_decode.py GUIDED_DIR FE_DIR LABEL2_DIR OUT_DIR
        --model FILE.s215 [--clips N] [--shard I/N] [--swap] [--max-gap 30] [--side 12] [--wk 120]"""
import json
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, "/home/wags/Documents/mtcuf/tools")
import wb_tile as W  # noqa: E402
from wb_tile import DU, M  # noqa: E402

import selector_alts as SA  # noqa: E402
from run_label_score import choose  # noqa: E402
from run_verify import arg, expected_starts  # noqa: E402


def dec(obs, starts, kept, sgn, wk):
    try:
        return W.decode_frames(obs, np.asarray(starts, np.int64), [0] * len(kept), wk, W.J, kept, sgn)
    except RuntimeError:
        return None


def gap(obs, sgn, exp, sel, left, right, slots, wk):
    """-> [(slot, unit, margin)] or None. left / right: {"units": [2], "starts": [2], "t_end" | "slot"} or None"""
    e0 = exp[slots[0]][0]
    if left and right:
        e1, ta, tb = exp[right["slot"]][0], left["t_end"], right["starts"][0]
        scale = (tb - ta) / max(e1 - e0, 1)
        if not 0.6 < scale < 1.6:
            return None
        gs = [ta + (exp[s][0] - e0) * scale for s in slots]
    elif left:
        gs = [left["t_end"] + (exp[s][0] - e0) for s in slots]
    else:
        e1 = exp[right["slot"]][0]
        gs = [right["starts"][0] - (e1 - exp[s][0]) for s in slots]
    kept = ([[u] for u in left["units"]] if left else []) + [sorted(sel[s]) for s in slots] + ([[u] for u in right["units"]] if right else [])
    starts = (left["starts"] if left else []) + gs + (right["starts"] if right else [])
    if gs[0] < 400 or any(b <= a for a, b in zip(starts, starts[1:])) or starts[-1] + 4000 >= len(obs):
        return None
    r = dec(obs, [int(round(t)) for t in starts], kept, sgn, wk)
    if r is None:
        return None
    off = 2 if left else 0
    return [(s, int(r["positions"][off + i]["unit"]), float(r["positions"][off + i]["conf"])) for i, s in enumerate(slots)]


def main():
    guided, fe_dir, lab2, out = (Path(a) for a in sys.argv[1:5])
    out.mkdir(parents=True, exist_ok=True)
    swap = "--swap" in sys.argv
    max_gap, side, wk = int(arg("--max-gap", 30)), int(arg("--side", 12)), int(arg("--wk", 120))
    picks = json.loads((guided / "picks.json").read_text())
    stems = sorted(p.stem for p in lab2.glob("*.json") if p.stem in picks)
    nc = int(arg("--clips", 0))
    if nc:
        stems = [stems[int(i * len(stems) / nc)] for i in range(nc)]
    si, sn = (int(v) for v in arg("--shard", "0/1").split("/"))
    M.lib()
    M.set_threads(4)
    W.BETA = 0.0
    for k, stem in enumerate(stems):
        dst = out / f"{stem}.json"
        if k % sn != si or dst.exists():
            continue
        t0 = time.time()
        rows = [dict(r, z=r["z"] - 3.0) for r in json.loads((lab2 / f"{stem}.json").read_text()) if r["src"] != "list"]
        anchors = sorted((r["slot0"], r["unit0"], r["n"]) for r in choose(rows, 0.0))
        pk = {int(s): u[0] for s, u in picks[stem].items()}
        if not anchors:
            dst.write_text(json.dumps({"n_slots": len(pk), "anchors": [], "gap": {}}))
            continue
        # wrong-audio control: a clip half the list away (another station / product, so no shared text)
        src = stems[(k + max(len(stems) // 2, 1)) % len(stems)] if swap else stem
        x, _ = sf.read(W.WAYBACK / f"{src}.wav", dtype="float32")
        obs = M.bandpass(x if x.ndim == 1 else x.mean(axis=1))
        try:
            exp = expected_starts(stem, fe_dir)
        except (OSError, ValueError):
            continue
        d = SA.dump(SA.DC.crs_times((W.WAYBACK / f"{stem}.txt").read_text(encoding="utf-8", errors="replace")))
        if d is None:
            continue
        sel = {}
        for s_, u_ in zip(d[:, 0].astype(np.int64), d[:, 1].astype(np.int64)):
            sel.setdefault(int(s_), set()).add(int(u_))
        # polarity from the first anchors, then every anchor's found starts
        vote = 0.0
        for s0, u0, n in anchors[:6]:
            if all(s in exp for s in range(s0, s0 + n)):
                st = [exp[s][0] for s in range(s0, s0 + n)]
                a, b = (dec(obs, st, [[u] for u in range(u0, u0 + n)], g, W.WK) for g in (1, -1))
                vote += (a["score"] if a else 0.0) - (b["score"] if b else 0.0)
        sgn = 1 if vote >= 0 else -1
        found = {}
        for s0, u0, n in anchors:
            if not all(s in exp for s in range(s0, s0 + n)):
                continue
            f = dec(obs, [exp[s][0] for s in range(s0, s0 + n)], [[u] for u in range(u0, u0 + n)], sgn, W.WK)
            if f is None:
                continue
            st = [p["start"] for p in f["positions"]]
            if any(b <= a for a, b in zip(st, st[1:])):
                continue
            found[s0] = {"n": n, "u0": u0, "st": st, "rho": f["rho"]}
        keys = sorted(found)
        res = {}

        def lend(s0):
            a = found[s0]
            n, u0 = a["n"], a["u0"]
            return {"units": [u0 + n - 2, u0 + n - 1], "starts": a["st"][-2:], "t_end": a["st"][-1] + float(DU[u0 + n - 1]) * a["rho"]}

        def rend(s0):
            a = found[s0]
            return {"units": [a["u0"], a["u0"] + 1], "starts": a["st"][:2], "slot": s0}

        def usable(slots, ci):
            return all(s in exp and exp[s][1] == ci and s in sel and sel[s] for s in slots)

        for i, s0 in enumerate(keys):
            ci = exp[s0][1]
            e = s0 + found[s0]["n"]
            nxt = keys[i + 1] if i + 1 < len(keys) and exp[keys[i + 1]][1] == ci else None
            prv_same = i > 0 and exp[keys[i - 1]][1] == ci
            jobs = []
            if nxt is not None and 0 < nxt - e <= max_gap:
                jobs.append((lend(s0), rend(nxt), list(range(e, nxt))))
            else:
                # no anchor after it within reach in this stretch: the next `side` half-phones, pinned on the left only
                sl = [s for s in range(e, e + side) if s in exp and exp[s][1] == ci and (nxt is None or s < nxt)]
                if sl:
                    jobs.append((lend(s0), None, sl))
                if nxt is not None:
                    sl = list(range(max(e + side, nxt - side), nxt))
                    if sl:
                        jobs.append((None, rend(nxt), sl))
            if not prv_same:
                sl = [s for s in range(s0 - side, s0) if s in exp and exp[s][1] == ci]
                if sl and sl[-1] == s0 - 1:
                    jobs.append((None, rend(s0), sl))
            for left, right, slots in jobs:
                if not slots or not usable(slots, ci):
                    continue
                g = gap(obs, sgn, exp, sel, left, right, slots, wk)
                for s, u, c in g or []:
                    if str(s) not in res or c > res[str(s)][1]:
                        res[str(s)] = [u, round(c, 3), pk.get(s, -1), int(bool(left)) + int(bool(right))]
        dst.write_text(json.dumps({"n_slots": len(pk), "anchors": [[s0, found[s0]["u0"], found[s0]["n"]] for s0 in keys], "gap": res}))
        print(f"{stem}: {len(keys)} anchors, {len(res)} gap half-phones decoded, polarity {sgn:+d}, {time.time() - t0:.0f} s", flush=True)


if __name__ == "__main__":
    main()
