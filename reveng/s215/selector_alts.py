"""Proposals from the selector's own candidates, not just its first choice (and not picked by the audio).
For every half-phone the learned selector weighs about 300 candidate units (SPFY_S215_DUMP_CANDS: landing cost,
per-unit cost, stay score). Consecutive candidates on consecutive half-phones, in one recording, form chains: the
runs the selector thought possible. Each chain of 4+ gets a score from the model's numbers alone, and the list is
written in run_label.py's stage-1 format, so run_label2.py can check the best few per position against the audio.
Because the audio did not pick them, a moderate bar is enough, and they can CORRECT the selector's first choice.
  source tom_env.sh; python selector_alts.py CLIPS_DIR PICKS.json OUT_DIR [--model FILE.s215]
  (clips = the keys of PICKS.json, made by guided_cands.py; --key DENSE_DIR prints how often the trusted run is offered)"""
import json
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

import donna_census as DC
from rank_fit import Voice
from tom_choice import VD, arg

SYNTH = "/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth"
MODEL = arg("--model", "/home/wags/ctmp/s2lab/s215model/tom.s215")
NMIN = 4


def dump(text):
    env = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    with tempfile.TemporaryDirectory() as td:
        tf, d = Path(td) / "t.txt", Path(td) / "c.txt"
        tf.write_text(text, encoding="utf-8")
        subprocess.run([SYNTH, "-s", "--no-update-check", "-f", str(tf), *DC.voice_args(VD), str(Path(td) / "o.wav")], capture_output=True,
                       env={**env, "SPFY_S215_MODEL": MODEL, "SPFY_S215_DUMP_CANDS": str(d)}, cwd="/home/wags/Documents/Speechify")
        if not d.exists():
            return None
        base, nxt, rows = 0, 0, []
        for ln in d.read_text().splitlines():
            if ln[0] == "#":
                base, nxt = nxt, nxt + int(ln.split()[1])
                continue
            a = ln.split()
            rows.append((base + int(a[0]), int(a[1]), float(a[2]), float(a[3]), float(a[4])))
        return np.array(rows, np.float64) if rows else None


def chains(rows, fidx):
    """[(score, slot0, unit0, n)]: maximal chains of NMIN+; score = minus the mean of (unit cost + stay score past
    the first unit) minus the first unit's landing cost shared over the chain"""
    slot, unit = rows[:, 0].astype(np.int64), rows[:, 1].astype(np.int64)
    o = np.lexsort((slot, unit - slot))
    slot, unit, e, uc, z = slot[o], unit[o], rows[o, 2], rows[o, 3], rows[o, 4]
    brk = np.r_[True, (np.diff(unit - slot) != 0) | (np.diff(slot) != 1) | (fidx[unit[1:]] != fidx[unit[:-1]])]
    first = np.flatnonzero(brk)
    last = np.r_[first[1:], len(slot)]
    out = []
    for a, b in zip(first, last):
        n = b - a
        if n < NMIN:
            continue
        cost = (e[a] + uc[a:b].sum() + z[a + 1:b].sum()) / n
        out.append((float(-cost), int(slot[a]), int(unit[a]), int(n)))
    out.sort(reverse=True)
    return out


def main():
    clips, out = Path(sys.argv[1]), Path(sys.argv[3])
    picks = json.loads(Path(sys.argv[2]).read_text())
    out.mkdir(parents=True, exist_ok=True)
    vo = Voice(VD)

    def one(stem):
        dst = out / f"{stem}.json"
        if dst.exists():
            return stem, True
        rows = dump(DC.crs_times((clips / f"{stem}.txt").read_text(encoding="utf-8", errors="replace")))
        if rows is None:
            return stem, False
        dst.write_text(json.dumps(chains(rows, vo.file_idx)[:5000]))
        return stem, True

    with ThreadPoolExecutor(8) as ex:
        ok = sum(r[1] for r in ex.map(one, sorted(picks)))
    print(f"{ok} of {len(picks)} clips: candidate chains written to {out}")
    key_dir = arg("--key", "")
    if not key_dir:
        return
    # trusted runs (4+ consecutive confident units of the key): offered among the best m chains per position?
    hit = {m: [0, 0] for m in (1, 2, 3, 5, 10)}
    tot = [0, 0]
    for stem in sorted(picks):
        f, c = Path(key_dir) / f"{stem}.json", out / f"{stem}.json"
        if not f.exists() or not c.exists():
            continue
        gold = {2 * q["p"] + q["h"]: q["unit"] for q in json.loads(f.read_text())["positions"] if q["conf"] >= 1.0}
        pk = {int(s): u[0] for s, u in picks[stem].items()}
        cands = json.loads(c.read_text())
        runs, cur = [], []
        for s in sorted(gold) + [None]:
            if s is not None and cur and s == cur[-1] + 1 and gold[s] == gold[cur[-1]] + 1:
                cur.append(s)
                continue
            if len(cur) >= NMIN:
                runs.append(cur)
            cur = [s] if s is not None else []
        for m in hit:
            cover, keep = {}, []
            for i, (_, s0, u0, n) in enumerate(cands):
                new = False
                for j in range(n):
                    lst = cover.setdefault(s0 + j, [])
                    if len(lst) < m:
                        lst.append(i)
                        new = True
                if new:
                    keep.append((s0, u0, n))
            diag = {}
            for s0, u0, n in keep:
                for j in range(n):
                    diag.setdefault(s0 + j, set()).add(u0 - s0)
            for run in runs:
                wrong = sum(pk.get(s) != gold[s] for s in run) >= 0.5 * len(run)
                got = sum((gold[s] - s) in diag.get(s, ()) for s in run) >= 0.8 * len(run)
                hit[m][wrong] += got
                if m == 1:
                    tot[wrong] += 1
    print(f"trusted runs of {NMIN}+ units: {tot[0]} the selector's first choice has right, {tot[1]} it has (mostly) WRONG")
    for m, (a, b) in hit.items():
        print(f"   best {m:2d} chains per position offer the trusted run: {100 * a / max(tot[0], 1):.1f}% of the right ones, {100 * b / max(tot[1], 1):.1f}% of the WRONG ones")


if __name__ == "__main__":
    main()
