#!/usr/bin/env python3
"""Choose corpus lines that cover the PITCH-FLAT contexts, and assign a pitch to each.

The gap is not coverage. Our inventory spans 5.95 st of edge pitch pooled over
all contexts -- the same as jill -- but only 2.92 st INSIDE any one context,
against her 5.89 ([[project_pools_are_pitch_flat_not_small]]). Every context in
her inventory samples her whole range; ours each sample one slice.

Two axes fix that, and this plans both:

  POSITION  each target context is covered by several DIFFERENT lines, so the
            triphone lands at different points in different declinations
  REGISTER  each selected line is rendered at several reference pitches. The
            style reference is a verified dial -- transfer slope +0.795 st per
            st, r = +0.882 -- so one line at K references is K registers for
            every context in it

⛔ Requested keys come from the ENGINE, one render per line with
`SPFY_SYNTH_DEBUG`, not from a re-derivation of the key formula. The formula is
`ctx[1]*10000 + ctx[2]*100 + ctx[3]` and re-implementing it would silently
optimise a different target if any part of the FE or the class map disagreed.

⚠ Lines are screened for the espeak traps BEFORE selection, not after: a
decimal truncates the rest of the utterance and abbreviations become letters
([[project_st2_frontend_is_espeak]]). A line that cannot render is worse than
no line, because it still consumes a slot in the cover.

    py vb_pitchcorpus.py --targets /home/wags/ctmp/vocab_gap/edgef0_gap_full.txt \\
        --lines /home/wags/ctmp/vocab_gap/texts_brown.txt --out /home/wags/ctmp/st2_pitch
"""
import argparse
import os
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

from vb_edgef0 import resolve, demand  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

BAD_TEXT = re.compile(r"\d|[A-Z]{2,}|[^\w\s,.;:'\-]")


def ref_f0(path):
    """Median F0 of a reference clip, or None if it is not usably voiced."""
    import soundfile as sf
    x, sr = sf.read(str(path), dtype="float64", always_2d=False)
    if x.ndim > 1:
        x = x.mean(axis=1)
    win, hop = int(0.04 * sr), int(0.01 * sr)
    lo, hi = int(sr / 340.0), int(sr / 65.0)
    if len(x) < win * 8:
        return None
    n = 1 + (len(x) - win) // hop
    idx = np.arange(win)[None, :] + hop * np.arange(n)[:, None]
    fr = x[idx]
    fr = fr - fr.mean(axis=1, keepdims=True)
    nf = 1 << (2 * win - 1).bit_length()
    F = np.fft.rfft(fr, nf, axis=1)
    ac = np.fft.irfft(F * np.conj(F), nf, axis=1)[:, :hi + 1]
    z = ac[:, :1]
    ac = ac / np.where(z <= 0, 1.0, z)
    seg = ac[:, lo:hi + 1]
    k = np.argmax(seg, axis=1)
    pk = seg[np.arange(seg.shape[0]), k]
    f0 = sr / (lo + k).astype(float)
    f0 = f0[pk > 0.42]
    return float(np.median(f0)) if f0.size >= 40 else None


def load_lines(paths):
    out = []
    seen = set()
    for p in paths:
        for ln in Path(p).read_text(encoding="utf-8",
                                    errors="replace").splitlines():
            ln = ln.strip()
            if not ln:
                continue
            if "|" in ln:
                _id, ln = ln.split("|", 1)
            ln = ln.strip()
            k = ln.lower()
            if k in seen or not (6 <= len(ln.split()) <= 28):
                continue
            if BAD_TEXT.search(ln):
                continue
            seen.add(k)
            out.append(ln)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", default="crsmara_st2Cd")
    ap.add_argument("--targets", required=True)
    ap.add_argument("--lines", action="append", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--n-targets", type=int, default=600)
    ap.add_argument("--n-lines", type=int, default=800)
    ap.add_argument("--redundancy", type=int, default=3,
                    help="distinct LINES wanted per target context")
    ap.add_argument("--refs-per-line", type=int, default=3)
    ap.add_argument("--buckets", type=int, default=8)
    ap.add_argument("--bank", default=r"/home/wags/ctmp/donna_refwide")
    ap.add_argument("--workers", type=int, default=14)
    ap.add_argument("--seed", type=int, default=4242)
    a = ap.parse_args()

    tgt = []
    for ln in Path(a.targets).read_text(encoding="utf-8").splitlines():
        f = ln.split("\t")
        if len(f) >= 6:
            tgt.append((int(f[0]), int(f[1]), float(f[5])))
    tgt.sort(key=lambda r: -r[2])
    targets = {k for k, _d, _s in tgt[:a.n_targets]}
    want = {k: d for k, d, _s in tgt[:a.n_targets]}
    print(f"{len(tgt):,} pitch-flat contexts on file, targeting the top "
          f"{len(targets):,}")

    lines = load_lines(a.lines)
    print(f"{len(lines):,} candidate lines survive the espeak screen")

    # ⚠ demand() AGGREGATES over the documents it is given, so it has to be
    # called once per line to get per-line key sets. Calling it once over the
    # whole list first would render every line for a total that is then thrown
    # away -- a full wasted pass over the corpus.
    print("asking the engine which keys each line requests ...")
    keysets = []
    from concurrent.futures import ThreadPoolExecutor

    def one(t):
        return demand(a.voice, [t], workers=1)

    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        for c in ex.map(one, lines):
            keysets.append(set(c) & targets)
    hit = [i for i, s in enumerate(keysets) if s]
    print(f"{len(hit):,} lines touch at least one target context")

    # greedy set cover with redundancy
    covered = Counter()
    chosen = []
    pool = set(hit)
    while pool and len(chosen) < a.n_lines:
        best, gain = None, 0
        for i in pool:
            g = sum(want[k] for k in keysets[i]
                    if covered[k] < a.redundancy)
            if g > gain:
                best, gain = i, g
        if best is None:
            break
        chosen.append(best)
        for k in keysets[best]:
            covered[k] += 1
        pool.discard(best)
    done = sum(1 for k in targets if covered[k] >= a.redundancy)
    part = sum(1 for k in targets if 0 < covered[k] < a.redundancy)
    dem_cov = sum(want[k] for k in targets if covered[k] > 0)
    print(f"\nselected {len(chosen):,} lines")
    print(f"  targets at redundancy >= {a.redundancy}: {done:,} "
          f"({100.0 * done / len(targets):.0f}%)")
    print(f"  targets touched but under redundancy: {part:,}")
    print(f"  demand covered: {100.0 * dem_cov / max(sum(want.values()), 1):.0f}%")

    # ⛔ Bucket by MEASURED F0, not by filename. The pitch-SHIFTED bank keeps
    # each clip's original `bNN_` prefix, so name-based bucketing would file a
    # clip shifted down four semitones next to its unshifted parent and the
    # planned registers would silently collapse.
    refs = sorted(Path(a.bank).glob("*.wav"))
    meas = []
    for p in refs:
        m = ref_f0(p)
        if m:
            meas.append((m, p))
    if not meas:
        print(f"no usable references in {a.bank}")
        return 1
    meas.sort()
    n_b = max(2, a.buckets)
    edges = np.percentile([m for m, _p in meas],
                          np.linspace(0, 100, n_b + 1))
    buckets = defaultdict(list)
    for m, p in meas:
        i = min(n_b - 1, int(np.searchsorted(edges, m, side="right") - 1))
        buckets[f"b{max(0, i):02d}"].append(p)
    bnames = sorted(buckets)
    print(f"reference bank: {len(meas)} clips spanning "
          f"{meas[0][0]:.1f}-{meas[-1][0]:.1f} Hz = "
          f"{12 * np.log2(meas[-1][0] / meas[0][0]):.2f} st "
          f"in {len(bnames)} buckets")
    if not bnames:
        print("no reference bank")
        return 1

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(a.seed)
    # ⛔ SPAN THE BANK, do not walk it. `step = len(bnames) // refs_per_line`
    # is 1 whenever refs_per_line >= half the bucket count, which picked five
    # CONSECUTIVE buckets from a random start -- each line spanned ~15 Hz of a
    # 24 Hz bank and the measured register separation came out at 1.24 st
    # instead of ~1.9. Place the picks evenly across the whole range instead,
    # endpoints included, with a sub-bucket jitter so lines do not all land on
    # the identical ladder.
    plan = []
    last = len(bnames) - 1
    for n, i in enumerate(chosen):
        if a.refs_per_line == 1:
            idxs = [last // 2]
        else:
            idxs = [int(round(j * last / (a.refs_per_line - 1)))
                    for j in range(a.refs_per_line)]
        jit = int(rng.integers(-1, 2))
        picks = [bnames[min(last, max(0, k + (jit if 0 < k < last else 0)))]
                 for k in idxs]
        for j, b in enumerate(picks):
            cand = buckets[b]
            ref = cand[int(rng.integers(0, len(cand)))]
            plan.append((f"st2_px{n:04d}_{j}", lines[i], ref.name))
    per_ref = defaultdict(list)
    for sid, txt, ref in plan:
        per_ref[ref].append(f"{sid}|{txt}")
    for ref, rows in per_ref.items():
        (out / f"lines__{ref[:-4]}.txt").write_text(
            "\n".join(rows) + "\n", encoding="utf-8")
    with (out / "plan.tsv").open("w", encoding="utf-8") as f:
        f.write("stem\tref\ttext\n")
        for sid, txt, ref in plan:
            f.write(f"{sid}\t{ref}\t{txt}\n")
    print(f"\n{len(plan):,} renders planned across {len(per_ref)} references"
          f"  -> {out}")
    print(f"  {a.refs_per_line} registers x {len(chosen):,} lines")
    return 0


if __name__ == "__main__":
    sys.exit(main())
