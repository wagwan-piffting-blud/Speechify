"""Re-sweep the F0 target weight against the NEW agreement metric.

`ABS_F0_WEIGHT` was swept before and called inert, but that verdict was scored
on 4-of-4 and 3-of-5 samples. We now have ~1,060 recovered S4 units, a 91.6%
recovery ceiling, and a paired per-slot statistic.

The hypothesis from cart_target_diff.py: our f0tr tree is RIGHT but its term is
UNDER-WEIGHTED. At slots where S4 differs from us, S4's unit sits at
delta*prec -0.002 against OUR f0tr target while our own pick sits at -0.683 --
we systematically choose below our own target because join cost drags us there.

TWO metrics per variant, and BOTH must move or the hypothesis is dead:

  1. our mean f0tr delta   should climb from -0.683 toward 0
  2. shared-UID agreement  should rise above the 39% / 36% baseline

Metric 1 moving alone is worthless: it only says the weight does what a weight
does. Metric 2 is the one that means we are reproducing S4. Predicting the
failure mode explicitly, because this is the exact shape that killed the
longer-unit and F0-selection claims: the delta moves, agreement does not.

VCF copies only -- the live file is never touched.

    /home/wags/.venvs/speechify/bin/python sweep_f0_weight.py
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
import soundfile as sf
from scipy import signal

try:
    from tqdm import tqdm
except ImportError:
    def tqdm(it, **kw):
        return it

sys.path.insert(0, str(Path(__file__).parent))
import vin_units as vu
import vcf_variant as vv
from vdb_fast import VdbSearcher

TOM = Path(r"/home/wags/Documents/Speechify/en-US/tom")
EXE = r"/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth"
VAR_DIR = Path(r"/home/wags/ctmp/vcf_variants")
MIN_NCC, NW, HOP, DUR = 0.95, 12, 0.030, 0.040
VIN_PATH = TOM / "tom.vin"          # --vin
MAX_CANDS = ""                      # --max-cands
SETS = [("NWS", Path(r"/home/wags/ctmp/nws_direct"),
         ["TOM-synopsis", "TOM-coastalwatersforecast", "TOM-localforecast"]),
        ("extra-refs", Path(r"/home/wags/ctmp/extra_refs"), None)]


def load8(p):
    x, sr = sf.read(str(p), dtype="float64")
    if x.ndim > 1:
        x = x.mean(1)
    if sr != 8000:
        g = np.gcd(sr, 8000)
        x = signal.resample_poly(x, 8000 // g, sr // g)
    return x


def render(text, out, vcf):
    env = os.environ.copy()
    for k in [k for k in env if k.startswith("SPFY_")]:
        env.pop(k, None)
    env["SPFY_SYNTH_DEBUG"] = "1"      # per-slot CART targets (NOT -v)
    env["SPFY_TC_DUMP"] = "1"
    env["SPFY_PATH_DUMP"] = "1"
    if MAX_CANDS:
        env["SPFY_MAX_CANDS"] = MAX_CANDS
    r = subprocess.run([EXE, str(VIN_PATH), str(TOM / "tom8.vdb"),
                        str(vcf), text, str(out)],
                       capture_output=True, text=True, env=env, check=False,
                       timeout=300)
    targets, pools, chosen = {}, {}, []
    for line in r.stderr.splitlines():
        if '"durt_mean"' in line:
            try:
                targets[int(json.loads(line)["hp"])] = json.loads(line)
            except ValueError:
                pass
        elif '"tc_dump"' in line:
            try:
                d = json.loads(line)
                pools[int(d["hp"])] = d["uids"]
            except ValueError:
                pass
        elif '"path_dump"' in line:
            try:
                chosen.extend(json.loads(line)["uids"])
            except ValueError:
                pass
    return targets, pools, chosen


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=12)
    ap.add_argument("--weights", default="0.2,0.4,0.8,1.6,3.2,6.4")
    ap.add_argument("--param", default="ABS_F0_WEIGHT")
    ap.add_argument("--vin", default=str(TOM / "tom.vin"))
    ap.add_argument("--max-cands", default="")
    args = ap.parse_args()
    global VIN_PATH, MAX_CANDS
    VIN_PATH = Path(args.vin)
    MAX_CANDS = args.max_cands
    weights = [w.strip() for w in args.weights.split(",")]

    units, _ = vu.load_units(TOM / "tom.vin")
    lookup = vu.build_lookup(units)
    names = json.loads((Path(r"/home/wags/ctmp/spfy_vdb_cache") /
                        "tom.feat.json").read_text())
    name2fid = {}
    for fid, nm in enumerate(names):
        if nm:
            name2fid.setdefault(nm, fid)

    jobs = []
    for label, base, stems in SETS:
        if stems is None:
            stems = sorted(p.stem for p in base.glob("*.wav"))
        for stem in stems:
            wj = base / f"{stem}.words.json"
            if not wj.exists():
                continue
            words = json.loads(wj.read_text())
            for i in range(0, len(words), NW):
                grp = words[i:i + NW]
                if len(grp) >= 4:
                    jobs.append((label, base / f"{stem}.wav", grp,
                                 " ".join(w["word"] for w in grp) + "."))
    print(f"{len(jobs)} chunks, sweeping {args.param} over {weights}",
          flush=True)

    # ---- S4 side: FIXED, independent of our VCF. Recover once. ----------
    searcher = VdbSearcher(TOM / "tom8.vdb", probe_len=int(DUR * 8000))
    if not searcher.verify():
        return 1
    L = int(DUR * 8000)
    refs, probes, meta = {}, [], []
    for idx, (label, refwav, grp, _t) in enumerate(jobs):
        if refwav not in refs:
            refs[refwav] = load8(refwav)
        xr = refs[refwav]
        lo, hi = int(grp[0]["start"] * 8000), int(grp[-1]["end"] * 8000)
        seg = xr[lo:min(hi, len(xr))]
        for s in range(0, len(seg) - L, int(HOP * 8000)):
            if np.sqrt(np.mean(seg[s:s + L] ** 2)) <= 0.02:
                continue
            probes.append(seg[s:s + L].astype(np.float32))
            meta.append(idx)
    best, pos = searcher.search(probes)
    s4_by_chunk = {}
    for idx, b, p in zip(meta, best, pos):
        if float(b) < MIN_NCC:
            continue
        nm, boff = searcher.locate(int(p))
        fid = name2fid.get(nm)
        if fid is None:
            continue
        u = vu.uid_at(lookup, units, fid, boff / 8.0, tol_ms=5)
        if u is not None:
            s4_by_chunk.setdefault(idx, set()).add(int(u))
    s4_by_label = {}
    for idx, s in s4_by_chunk.items():
        s4_by_label.setdefault(jobs[idx][0], set()).update(s)
    print("S4 units recovered: "
          + ", ".join(f"{k} {len(v)}" for k, v in s4_by_label.items()),
          flush=True)

    VAR_DIR.mkdir(parents=True, exist_ok=True)
    print(f"\n{'weight':>8s} {'f0tr delta':>11s} {'|f0tr|':>8s} "
          + "  ".join(f"{k:>12s}" for k in s4_by_label))
    print("-" * 62)
    baseline = None
    for w in weights:
        vcf = (TOM / "tom.vcf") if w == "BASE" else vv.write_variant(
            TOM / "tom.vcf", VAR_DIR / f"tom_{args.param}_{w}.vcf",
            {args.param: w})
        t0 = time.time()
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            out = list(ex.map(
                lambda t: render(t[1][3], Path(rf"/home/wags/ctmp/_sw_{t[0]}.wav"),
                                 vcf),
                list(enumerate(jobs))))
        deltas, ours_by_label = [], {}
        for idx, (targets, pools, chosen) in enumerate(out):
            label = jobs[idx][0]
            ours_by_label.setdefault(label, set()).update(
                u for u in chosen if 0 <= u < len(units))
            s4u = s4_by_chunk.get(idx, set())
            for u in s4u:
                hits = [hp for hp, uids in pools.items() if u in uids]
                if len(hits) != 1:
                    continue
                hp = hits[0]
                if hp >= len(chosen) or hp not in targets:
                    continue
                o = chosen[hp]
                if o == u or o < 0 or o >= len(units):
                    continue
                t = targets[hp]
                fm, fp = float(t["f0tr_mean"]), float(t["f0tr_var"])
                if fp <= 0:
                    continue
                deltas.append((float(units["f0_start"][o]) - fm) * fp)
        d = np.array(deltas) if deltas else np.array([np.nan])
        agree = []
        for label, s4s in s4_by_label.items():
            o = ours_by_label.get(label, set())
            agree.append(100.0 * len(s4s & o) / max(1, len(s4s)))
        row = (f"{w:>8s} {d.mean():11.3f} {np.abs(d).mean():8.3f} "
               + "  ".join(f"{a:11.1f}%" for a in agree)
               + f"   [{time.time()-t0:.0f}s, n={len(deltas)}]")
        print(row, flush=True)
        if baseline is None:
            baseline = (d.mean(), agree)

    print("\nS4 sits at f0tr delta -0.002; our baseline is about -0.683.")
    print("BOTH columns must move. If the delta climbs toward 0 and")
    print("agreement stays flat, the weight is NOT the mechanism -- the same")
    print("shape that killed the longer-unit and F0-selection claims.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
