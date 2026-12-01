"""Re-run the interventions on the VALID (per-chunk) agreement metric.

The pooled "% of theirs" figure is a unit-frequency floor: unrelated text
scores the same 39.1% (tools/agreement_null.py). Every agreement conclusion
from 2026-08-05 was scored on it and is therefore UNKNOWN, not negative.

PER-CHUNK agreement is valid -- 23.7% real vs ~3% shifted-null, 7x
separation -- because a unit only counts if it appears in our render of THE
SAME twelve words, not anywhere in six minutes of audio.

Every condition reports its own null (pairing shifted by 13 chunks) so the
separation is verified per row rather than assumed once.

Costs are kept down by doing the expensive work once:
  - S4 recovery is independent of our VIN/VCF -> computed once, CACHED to
    disk, so reruns skip the GPU sweep entirely.
  - renders run 12-way parallel.
  - the VDB searcher (and its ~120 MB of precomputed transforms) is built
    only when the cache is cold.

    /home/wags/.venvs/speechify/bin/python sweep_conditions.py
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

TOM = Path(r"/home/wags/Documents/Speechify/en-US/tom")
EXE = r"/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth"
VAR_DIR = Path(r"/home/wags/ctmp/vcf_variants")
CACHE = Path(r"/home/wags/ctmp/s4_recovery_cache.json")
MIN_NCC, NW, HOP, DUR = 0.95, 12, 0.030, 0.040
NULL_SHIFT = 13
SETS = [("NWS", Path(r"/home/wags/ctmp/nws_direct"),
         ["TOM-synopsis", "TOM-coastalwatersforecast", "TOM-localforecast"]),
        ("extra-refs", Path(r"/home/wags/ctmp/extra_refs"), None)]

# (label, VIN, ABS_F0_WEIGHT, SPFY_MAX_CANDS)
CONDITIONS = [
    ("baseline",        TOM / "tom.vin",        "0.2", ""),
    ("weight 0.8",      TOM / "tom.vin",        "0.8", ""),
    ("weight 3.2",      TOM / "tom.vin",        "3.2", ""),
    ("pools backoff",   Path(r"/home/wags/ctmp/tom_s4.vin"),     "0.2", ""),
    ("pools center",    Path(r"/home/wags/ctmp/tom_center.vin"), "0.2", "6000"),
    ("center + w0.8",   Path(r"/home/wags/ctmp/tom_center.vin"), "0.8", "6000"),
]


def load8(p):
    x, sr = sf.read(str(p), dtype="float64")
    if x.ndim > 1:
        x = x.mean(1)
    if sr != 8000:
        g = np.gcd(sr, 8000)
        x = signal.resample_poly(x, 8000 // g, sr // g)
    return x


def build_jobs():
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
    return jobs


def recover_s4(jobs, units, lookup, name2fid):
    """S4's units per chunk. Independent of our VIN/VCF -> cache it."""
    if CACHE.exists():
        raw = json.loads(CACHE.read_text())
        if raw.get("n_jobs") == len(jobs):
            print(f"S4 recovery: cache hit ({CACHE})", flush=True)
            return {int(k): set(v) for k, v in raw["by_chunk"].items()}
    from vdb_fast import VdbSearcher
    searcher = VdbSearcher(TOM / "tom8.vdb", probe_len=int(DUR * 8000))
    if not searcher.verify():
        raise SystemExit("search self-test FAILED")
    L = int(DUR * 8000)
    refs, probes, meta = {}, [], []
    for idx, (_lab, refwav, grp, _t) in enumerate(jobs):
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
    out = {}
    for idx, b, p in zip(meta, best, pos):
        if float(b) < MIN_NCC:
            continue
        nm, boff = searcher.locate(int(p))
        fid = name2fid.get(nm)
        if fid is None:
            continue
        u = vu.uid_at(lookup, units, fid, boff / 8.0, tol_ms=5)
        if u is not None:
            out.setdefault(idx, set()).add(int(u))
    CACHE.write_text(json.dumps(
        {"n_jobs": len(jobs),
         "by_chunk": {str(k): sorted(v) for k, v in out.items()}}))
    print(f"S4 recovery: computed and cached -> {CACHE}", flush=True)
    return out


def render_one(a):
    i, text, vin, vcf, maxc = a
    env = os.environ.copy()
    for k in [k for k in env if k.startswith("SPFY_")]:
        env.pop(k, None)
    env["SPFY_PATH_DUMP"] = "1"
    if maxc:
        env["SPFY_MAX_CANDS"] = maxc
    r = subprocess.run([EXE, str(vin), str(TOM / "tom8.vdb"), str(vcf),
                        text, str(Path(rf"/home/wags/ctmp/_sc_{i}.wav"))],
                       capture_output=True, text=True, env=env, check=False,
                       timeout=600)
    out = []
    for line in r.stderr.splitlines():
        if '"path_dump"' in line:
            try:
                out.extend(json.loads(line)["uids"])
            except ValueError:
                pass
    return set(u for u in out if u >= 0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=12)
    ap.add_argument("--refresh", action="store_true",
                    help="ignore the S4 recovery cache")
    args = ap.parse_args()
    if args.refresh and CACHE.exists():
        CACHE.unlink()

    units, _ = vu.load_units(TOM / "tom.vin")
    lookup = vu.build_lookup(units)
    names = json.loads((Path(r"/home/wags/ctmp/spfy_vdb_cache") /
                        "tom.feat.json").read_text())
    name2fid = {}
    for fid, nm in enumerate(names):
        if nm:
            name2fid.setdefault(nm, fid)

    jobs = build_jobs()
    print(f"{len(jobs)} chunks", flush=True)
    s4 = recover_s4(jobs, units, lookup, name2fid)
    print(f"S4 units in {len(s4)} chunks, "
          f"{sum(len(v) for v in s4.values())} total", flush=True)

    VAR_DIR.mkdir(parents=True, exist_ok=True)
    n = len(jobs)
    print(f"\n{'condition':16s} {'per-chunk':>10s} {'null':>7s} "
          f"{'ratio':>6s} {'pooled(void)':>13s} {'time':>7s}")
    print("-" * 68)
    base = None
    for name, vin, w, maxc in CONDITIONS:
        if not Path(vin).exists():
            print(f"{name:16s} SKIPPED — {vin} missing")
            continue
        vcf = (TOM / "tom.vcf") if w == "0.2" else vv.write_variant(
            TOM / "tom.vcf", VAR_DIR / f"tom_ABS_F0_WEIGHT_{w}.vcf",
            {"ABS_F0_WEIGHT": w})
        t0 = time.time()
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            ours = list(tqdm(
                ex.map(render_one,
                       [(i, j[3], vin, vcf, maxc)
                        for i, j in enumerate(jobs)]),
                total=n, desc=name, unit="chunk", leave=False))
        real, null = [], []
        pooled_a, pooled_b = set(), set()
        for idx, s4u in s4.items():
            if not s4u or idx >= n:
                continue
            real.append(len(s4u & ours[idx]) / len(s4u))
            null.append(len(s4u & ours[(idx + NULL_SHIFT) % n]) / len(s4u))
            pooled_a |= s4u
            pooled_b |= ours[idx]
        r_, u_ = 100.0 * float(np.mean(real)), 100.0 * float(np.mean(null))
        pooled = 100.0 * len(pooled_a & pooled_b) / max(1, len(pooled_a))
        mark = ""
        if base is None:
            base = r_
        elif r_ > base + 1.0:
            mark = "  <-- BETTER"
        elif r_ < base - 1.0:
            mark = "  (worse)"
        print(f"{name:16s} {r_:9.1f}% {u_:6.1f}% {r_/max(u_,0.01):6.1f}x "
              f"{pooled:12.1f}% {time.time()-t0:6.0f}s{mark}")

    print("\nper-chunk is the REAL metric; 'null' is the same comparison with")
    print("the chunk pairing shifted 13, i.e. our render of DIFFERENT text.")
    print("'pooled' is shown only to demonstrate it stays ~39% regardless —")
    print("that is the broken metric, kept visible so it is not trusted again.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
