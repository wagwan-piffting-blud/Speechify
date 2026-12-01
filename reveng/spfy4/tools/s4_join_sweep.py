"""Sweep the JOIN side against S4, scoring agreement AND acoustic distance.

Why this and not another target-cost sweep:

  The paired CART result found S4's units land essentially ON our own f0tr
  target (-0.002) while OUR picks sit 0.68 BELOW it (160u/85d, p=1.9e-6).
  That says the selector is dragged off a target it already has right.
  Raising ABS_F0_WEIGHT then made agreement WORSE (23.7% -> 15.9%) -- which
  means the F0 target is not under-weighted; something is COMPETING with it.
  The join side is that competitor and has never been swept against S4.

Two levers, both already wired and env-gated (spfy_synth.c:905-928, 3735):

  SPFY_JOIN_W_APPLY=1 + SPFY_JOIN_W   applies `cost = w*cell + off` to
      hash-HIT cells. Off by default because it costs S3 fidelity
      (Tom 100% -> 93.2% path UID on 2026-07-20). That test asked whether it
      matches S3, not S4 -- and a worse S3 score is exactly what a genuinely
      different S4 weighting would produce.

  MISSING_JOIN_COST (VCF, default 1000.0) is huge by design, so the DP almost
      only uses same-recording runs and hash hits. THIS MAY BE WHY POOL
      WIDENING DID NOTHING: making S4's units reachable in the pool is
      useless if the join to them costs 1000. Lowering it opens exactly the
      transitions widening could not.

Scored two ways, both validated today (reveng/spfy4/18_metric_and_dialect.md):
  - per-chunk unit agreement, with its shifted-pairing null per row
  - CMVN-MFCC + DTW acoustic distance to the same reference chunk, compared
    to baseline PAIRED PER CHUNK (channel and content cancel), sign-tested

    /home/wags/.venvs/speechify/bin/python s4_join_sweep.py
"""
import argparse
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from scipy import stats

try:
    from tqdm import tqdm
except ImportError:
    def tqdm(it, **kw):
        return it

sys.path.insert(0, str(Path(__file__).parent))
import sweep_conditions as sc
import metric_validate as mv
import vcf_variant as vv

OUTDIR = Path(r"/home/wags/ctmp/s4_join_sweep")
NULL_SHIFT = 13

# (label, env dict, vcf overrides or None)
CONDITIONS = [
    ("baseline",          {}, None),
    ("joinw 0.2",         {"SPFY_JOIN_W_APPLY": "1", "SPFY_JOIN_W": "0.2"}, None),
    ("joinw 0.5",         {"SPFY_JOIN_W_APPLY": "1", "SPFY_JOIN_W": "0.5"}, None),
    ("joinw 0.7 (vcf)",   {"SPFY_JOIN_W_APPLY": "1", "SPFY_JOIN_W": "0.7"}, None),
    ("joinw 1.5",         {"SPFY_JOIN_W_APPLY": "1", "SPFY_JOIN_W": "1.5"}, None),
    # MISSING_JOIN_COST is in no shipped VCF, so it is swept via the
    # SPFY_MISSING_JOIN env override (spfy_synth.c), not a VCF variant.
    ("missjoin 20",       {"SPFY_MISSING_JOIN": "20.0"}, None),
    ("missjoin 50",       {"SPFY_MISSING_JOIN": "50.0"}, None),
    ("missjoin 200",      {"SPFY_MISSING_JOIN": "200.0"}, None),
    ("missjoin 500",      {"SPFY_MISSING_JOIN": "500.0"}, None),
    ("missjoin 2000",     {"SPFY_MISSING_JOIN": "2000.0"}, None),
    ("miss50 + joinw0.5", {"SPFY_MISSING_JOIN": "50.0",
                           "SPFY_JOIN_W_APPLY": "1",
                           "SPFY_JOIN_W": "0.5"}, None),
]


def render(a):
    ci, i, text, vcf, env_extra, outdir = a
    out = Path(outdir) / f"c{ci}_{i}.wav"
    env = os.environ.copy()
    for k in [k for k in env if k.startswith("SPFY_")]:
        env.pop(k, None)
    env["SPFY_PATH_DUMP"] = "1"
    env.update(env_extra)
    r = subprocess.run([sc.EXE, str(sc.TOM / "tom.vin"),
                        str(sc.TOM / "tom8.vdb"), str(vcf), text, str(out)],
                       capture_output=True, text=True, env=env, check=False,
                       timeout=600)
    uids = []
    for line in r.stderr.splitlines():
        if '"path_dump"' in line:
            try:
                uids.extend(json.loads(line)["uids"])
            except ValueError:
                pass
    return set(u for u in uids if u >= 0), out


def run_sweep(conditions, outdir, workers=12, control=None):
    """Score `conditions` on both validated metrics.

    conditions: list of (label, env_dict, vcf_overrides_or_None)
    control:    label of a condition that MUST move the output. If it does
                not, the harness cannot see this class of change and every
                null in the table is uninterpretable -- the MISSING_JOIN_COST
                lesson (reveng/spfy4/19_join_sweep.md).
    """
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    Path(sc.VAR_DIR).mkdir(parents=True, exist_ok=True)

    s4 = {int(k): set(v) for k, v in
          json.loads(Path(sc.CACHE).read_text())["by_chunk"].items()}
    jobs = sc.build_jobs()
    n = len(jobs)
    print(f"{n} chunks; S4 units in {len(s4)}\n", flush=True)

    # reference MFCCs
    refs, refmf = {}, {}
    for i, (_lab, wav, grp, _t) in enumerate(jobs):
        if wav not in refs:
            refs[wav] = sc.load8(wav)
        x = refs[wav]
        lo, hi = int(grp[0]["start"] * mv.SR), int(grp[-1]["end"] * mv.SR)
        refmf[i] = mv.mfcc(x[lo:min(hi, len(x))])

    print(f"{'condition':20s} {'agree':>7s} {'null':>6s} {'dist':>8s} "
          f"{'vs base':>9s} {'better':>9s} {'p':>9s} {'time':>6s}")
    print("-" * 84)

    base_dist = None
    base_agree = None
    moved = {}
    for ci, (label, env_extra, vcfov) in enumerate(conditions):
        vcf = sc.TOM / "tom.vcf"
        if vcfov:
            try:
                vcf = vv.write_variant(
                    sc.TOM / "tom.vcf",
                    Path(sc.VAR_DIR) / f"js_{ci}.vcf", vcfov)
            except BaseException as e:      # write_variant may SystemExit
                print(f"{label:20s} SKIPPED - vcf variant failed: {e}")
                continue
        t0 = time.time()
        tasks = [(ci, i, jobs[i][3], vcf, env_extra, outdir)
                 for i in range(n)]
        with ThreadPoolExecutor(max_workers=workers) as ex:
            res = list(tqdm(ex.map(render, tasks), total=n,
                            desc=label, unit="chunk", leave=False))

        real, nul, dists = [], [], {}
        ours = [r[0] for r in res]
        for i in range(n):
            s = s4.get(i)
            if s:
                real.append(len(s & ours[i]) / len(s))
                nul.append(len(s & ours[(i + NULL_SHIFT) % n]) / len(s))
            if refmf.get(i) is not None and res[i][1].exists():
                d = mv.dtw_dist(mv.mfcc(sc.load8(res[i][1])), refmf[i])
                if d is not None:
                    dists[i] = d
        a = 100.0 * float(np.mean(real)) if real else float("nan")
        u = 100.0 * float(np.mean(nul)) if nul else float("nan")
        md = float(np.mean(list(dists.values()))) if dists else float("nan")

        if base_dist is None:
            base_dist, base_agree = dict(dists), a
            print(f"{label:20s} {a:6.1f}% {u:5.1f}% {md:8.4f} "
                  f"{'--':>9s} {'--':>9s} {'--':>9s} "
                  f"{time.time()-t0:5.0f}s")
            continue

        common = [i for i in dists if i in base_dist]
        dd = [dists[i] - base_dist[i] for i in common]
        moved[label] = sum(1 for x in dd if x != 0.0)
        better = sum(1 for x in dd if x < 0)
        p = (stats.wilcoxon(dd).pvalue if len(dd) > 5 and any(dd)
             else float("nan"))
        mark = ""
        if a > base_agree + 1.0 and better > len(dd) * 0.6 and p < 0.05:
            mark = "  <== BOTH BETTER"
        elif a > base_agree + 1.0:
            mark = "  (agree up)"
        elif better > len(dd) * 0.6 and p < 0.05:
            mark = "  (sounds closer)"
        print(f"{label:20s} {a:6.1f}% {u:5.1f}% {md:8.4f} "
              f"{np.mean(dd):+9.4f} {better:4d}/{len(dd):<4d} {p:9.3g} "
              f"{time.time()-t0:5.0f}s{mark}")

    print("\nagree = per-chunk unit agreement with S4 (higher better)")
    print("dist  = CMVN-MFCC/DTW distance to the SAME reference "
          "(lower better)")
    print("vs base / better / p = PAIRED per chunk against baseline, "
          "Wilcoxon signed-rank")
    print("Both metrics validated 2026-08-05 "
          "(reveng/spfy4/18_metric_and_dialect.md).")

    # ---- how many conditions changed the output at all? ----------------
    dead = [k for k, v in moved.items() if v == 0]
    print(f"\nconditions that changed NOTHING (0/{n} chunks): "
          f"{dead if dead else 'none'}")
    if control is not None:
        cm = moved.get(control)
        print(f"POSITIVE CONTROL '{control}': changed {cm} chunks")
        if not cm:
            print("  -> the harness CANNOT SEE this class of change.")
            print("     Every null in the table above is uninterpretable.")
            print("     TEST VOID.")
            return 1
        print("  -> control moved the output; nulls above are real nulls.")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=12)
    args = ap.parse_args()
    return run_sweep(CONDITIONS, OUTDIR, args.workers)


if __name__ == "__main__":
    sys.exit(main())
