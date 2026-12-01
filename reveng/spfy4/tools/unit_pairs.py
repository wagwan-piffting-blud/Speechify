"""Paired S3-vs-S4 unit observations, fast.

Three speed fixes over the first version, which needed ~80 minutes:

  1. OUR side needs no search at all. SPFY_TRACE_UNITS prints `t=<ms>
     file=<idx> lp=<local_pos> dur=<span>` per push, and (file_idx,
     local_pos) is an exact key into the unit table. Halves the work and
     removes our-side matching error entirely.
  2. The REFERENCE side is searched in ONE batched sweep. The searcher
     shares the haystack transform across every probe in a batch, so calling
     it once per chunk swept the 124-minute database 78 times over.
  3. vdb_fast.VdbSearcher replaces vdb_index: the haystack's block FFTs are
     precomputed ONCE instead of per batch, and the sweep runs on the GPU.
     65x on top of the above.

The searcher swap is not only faster, it is MORE CORRECT. vdb_index shipped
a fine-refinement window of 4*decim, too narrow to contain the true position
on ~5% of probes, which under-reported those NCCs by up to 0.16. Every number
this script printed before 2026-08-05 was a lower bound; `verify()` below is
the gate that catches a recurrence.

    python unit_pairs.py            # NWS direct-synthesis sample
    python unit_pairs.py --control  # add the 2007 "Direct CRS Audio" control
"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy import signal, stats

sys.path.insert(0, str(Path(__file__).parent))
import vin_units as vu
from vdb_fast import VdbSearcher

TOM = Path(r"/home/wags/Documents/Speechify/en-US/tom")
EXE = r"/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth"
EXE_TRACE = r"/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth_trace"
MIN_NCC, NW, HOP, DUR = 0.95, 12, 0.030, 0.040
VIN_PATH = TOM / "tom.vin"      # --vin; the unit TABLE is identical in a
MAX_CANDS = ""                  # widened VIN, so uids stay comparable
FIELDS = ["dur_like", "phone_center", "f0_start", "f0_end", "f0_mid",
          "f0_ctx", "flag_b", "context_cost", "sp_syl_in_phrase",
          "sp_syl_type", "sp_word_in_phrase", "sp_syl_in_word"]


def load8(p):
    x, sr = sf.read(str(p), dtype="float64")
    if x.ndim > 1:
        x = x.mean(1)
    if sr != 8000:
        g = np.gcd(sr, 8000)
        x = signal.resample_poly(x, 8000 // g, sr // g)
    return x


def render_traced(text, out):
    """-> [(start_ms, end_ms, uid)] for our own render, on REAL output time.

    Uses the live NDJSON trace, not SPFY_TRACE_UNITS. The stderr trace's `t`
    is NOMINAL time: it accumulates `nominal_n`, while WSOLA's crossfade eats
    eff_ola samples at every aligned join, so real output runs ~2.6% short and
    the two clocks separate by 52 samples within three units. Deriving spans
    by walking `dur_like` on top of that compounded the error until the truth
    lookup was wrong more often than right — the self-control measured 13.2%
    exact-match against our OWN render.

    The live trace emits `sink->n_samples_written` and the resolved uid
    directly, so there is nothing left to reconstruct.
    """
    env = os.environ.copy()
    for k in [k for k in env if k.startswith("SPFY_PROSODY")]:
        env.pop(k, None)
    if MAX_CANDS:
        env["SPFY_MAX_CANDS"] = MAX_CANDS
    r = subprocess.run([EXE_TRACE, "--trace-stream",
                        str(VIN_PATH), str(TOM / "tom8.vdb"),
                        str(TOM / "tom.vcf"), text, str(out)],
                       capture_output=True, text=True, env=env, check=False,
                       timeout=180)
    ev = []
    for line in r.stdout.splitlines():
        line = line.strip()
        if not line.startswith("{") or '"unit"' not in line:
            continue
        try:
            d = json.loads(line)["data"]
        except (ValueError, KeyError):
            continue
        ev.append((int(d["t"]), int(d["uid"]), int(d.get("run", 1))))
    ev.sort()
    total = ev[-1][0] + 8000 if ev else 0          # tail guard, 1 s
    spans = []
    for i, (t, uid, run) in enumerate(ev):
        end = ev[i + 1][0] if i + 1 < len(ev) else total
        if run <= 1:
            spans.append((t / 8.0, end / 8.0, uid))
            continue
        # A push may collapse a RUN of consecutive uids. Split the push's
        # REAL extent between them in proportion to their nominal lengths;
        # the residual error is bounded by one push instead of accumulating.
        ds = [max(1, int(UNITS["dur_like"][uid + k])) for k in range(run)]
        tot = float(sum(ds))
        acc = float(t)
        for k, d in enumerate(ds):
            nxt = acc + (end - t) * (d / tot)
            spans.append((acc / 8.0, nxt / 8.0, uid + k))
            acc = nxt
    return spans


def uid_at_time(spans, ms):
    for a, b, u in spans:
        if a <= ms < b:
            return u
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--control", action="store_true")
    ap.add_argument("--yt", action="store_true",
                    help="add the off-air YouTube TPT-WX captures")
    ap.add_argument("--extra", action="store_true",
                    help="add every reference in /home/wags/ctmp/extra_refs")
    ap.add_argument("--selfctl", action="store_true",
                    help="also push OUR OWN render through the identical "
                         "probe pipeline (bias control + recovery ceiling)")
    ap.add_argument("--vin", default=str(TOM / "tom.vin"),
                    help="VIN to render with, e.g. /home/wags/ctmp/tom_center.vin")
    ap.add_argument("--max-cands", default="",
                    help="SPFY_MAX_CANDS override (lifts the 512 clamp)")
    args = ap.parse_args()

    global UNITS, VIN_PATH, MAX_CANDS
    VIN_PATH = Path(args.vin)
    MAX_CANDS = args.max_cands
    print(f"rendering with {VIN_PATH}"
          + (f", SPFY_MAX_CANDS={MAX_CANDS}" if MAX_CANDS else ""))
    UNITS, names = vu.load_units(TOM / "tom.vin")
    lookup = vu.build_lookup(UNITS)
    name2fid = {}
    for fid, nm in enumerate(names):
        if nm:
            name2fid.setdefault(nm, fid)
    print(f"{len(UNITS)} units in the table", flush=True)
    searcher = VdbSearcher(TOM / "tom8.vdb", probe_len=int(DUR * 8000))
    if not searcher.verify():
        print("SEARCH SELF-TEST FAILED — refusing to report numbers")
        return 1

    jobs = []          # (tag, ref_wav, words, chunk_wav, spans)
    OUT = Path(r"/home/wags/ctmp/nws_direct")
    CH = OUT / "chunks"
    CH.mkdir(parents=True, exist_ok=True)
    # NB: labels become filenames — no '?', ':' or other characters Windows
    # rejects, or every render fails silently and the set vanishes.
    sets = [("NWS", OUT, ["TOM-synopsis", "TOM-coastalwatersforecast",
                          "TOM-localforecast"])]
    if args.control:
        # 2007 "Direct ... CRS Audio". The DATE IS UNCERTAIN — could be S3 or
        # S4 era — so this is not a validated control. It is a weak era
        # classifier: given a sound method, an S3 source should land near
        # 100% agreement and an S4 source near 60%. It cannot validate the
        # method and date itself from the same number.
        sets.append(("2007-direct", Path(r"/home/wags/ctmp/yt_test"),
                     ["Direct_NOAA_Weather_Radio_CRS_Audio_-_To"]))
    if args.extra:
        # Additional references as they arrive. CYSHWRRKS is a Cheyenne WFO
        # Rock Springs product, 86 s, supplied 2026-08-05. It is a 24 kbps
        # MP3 and STILL clears 0.95 on 8.4% of probes (max 0.993), between
        # the NWS direct files (~14%) and off-air (0.08%) — and its good
        # windows are spread over the whole file rather than clustered in one
        # clean passage. Transcript hand-corrected first; see the notes in
        # 13_yt_transcript_fixes.md for why that is not optional.
        extra = Path(r"/home/wags/ctmp/extra_refs")
        stems = sorted(p.stem for p in extra.glob("*.wav"))
        if stems:
            sets.append(("extra-refs", extra, stems))
    if args.yt:
        # OFF-AIR YouTube captures, 2010-2012 (TPT-WX and NWR direct-tune).
        # Only ~3 of 8 produced any window at/above 0.95, so most probes here
        # will be discarded by MIN_NCC — that is the point of the threshold,
        # not a reason to lower it. They are folded in purely to enlarge n.
        yt = Path(r"/home/wags/ctmp/yt_test")
        stems = sorted(p.stem for p in yt.glob("*.wav")
                       if not p.stem.startswith("Direct_"))
        sets.append(("yt-offair", yt, stems))

    t0 = time.time()
    for label, base, stems in sets:
        for stem in stems:
            wj = base / f"{stem}.words.json"
            if not wj.exists():
                print(f"   {stem}: no transcript, skipping", flush=True)
                continue
            words = json.loads(wj.read_text())
            for i in range(0, len(words), NW):
                grp = words[i:i + NW]
                if len(grp) < 4:
                    continue
                wav = CH / f"{label}_{stem[:24]}_{i:04d}.wav"
                spans = render_traced(
                    " ".join(w["word"] for w in grp) + ".", wav)
                if spans:
                    jobs.append((label, base / f"{stem}.wav", grp, wav, spans))
    print(f"1. rendered+traced {len(jobs)} chunks in {time.time()-t0:.0f}s",
          flush=True)

    # ---- 2. ONE batched search over every reference probe ----------------
    t0 = time.time()
    refs, probes, meta = {}, [], []
    L = int(DUR * 8000)
    for label, refwav, grp, wav, spans in jobs:
        if refwav not in refs:
            refs[refwav] = load8(refwav)
        xr = refs[refwav]
        lo, hi = int(grp[0]["start"] * 8000), int(grp[-1]["end"] * 8000)
        seg = xr[lo:min(hi, len(xr))]
        n_ours = max(1.0, spans[-1][1])
        for s in range(0, len(seg) - L, int(HOP * 8000)):
            if np.sqrt(np.mean(seg[s:s + L] ** 2)) <= 0.02:
                continue
            probes.append(seg[s:s + L].astype(np.float32))
            meta.append((label, spans, s / max(1, len(seg)), n_ours))
    print(f"2. {len(probes)} reference probes -> one batched sweep ...",
          flush=True)
    best, pos = searcher.search(probes)
    print(f"   {time.time()-t0:.0f}s", flush=True)

    # ---- 3. compare DISTRIBUTIONS, not pairs -----------------------------
    # Positional pairing inside a chunk proved unusable: it matched the same
    # phone only 7% of the time, i.e. essentially at random, so its 0%
    # same-unit rate measured the pairing rather than the engines. Both sides
    # render the SAME TEXT, so the unit POPULATIONS can be compared directly
    # and no alignment is needed.
    theirs, ours = {}, {}
    for (label, spans, frac, n_ours), b, p in zip(meta, best, pos):
        if float(b) < MIN_NCC:
            continue
        nm, boff = searcher.locate(int(p))
        fid = name2fid.get(nm)
        if fid is None:
            continue
        u4 = vu.uid_at(lookup, UNITS, fid, boff / 8.0, tol_ms=5)
        if u4 is not None:
            theirs.setdefault(label, []).append(int(u4))
    for label, refwav, grp, wav, spans in jobs:
        ours.setdefault(label, []).extend(int(u) for _, _, u in spans)

    # ---- 2b. SELF-CONTROL ------------------------------------------------
    # The reference population is not a sample of S4's units, it is the subset
    # this pipeline could RECOVER: loud enough to clear the RMS gate and
    # periodic enough to reach NCC 0.95. Pushing OUR OWN render — whose units
    # we know exactly from the trace — through the same pipeline measures that
    # bias on data with ground truth, and gives the ceiling any agreement
    # figure has to be read against.
    ours_rec, self_hits, self_tot = {}, 0, 0
    if args.selfctl:
        t0 = time.time()
        sprobes, smeta = [], []
        for label, refwav, grp, wav, spans in jobs:
            if not wav.exists():
                continue
            xo = load8(wav)
            for s in range(0, len(xo) - L, int(HOP * 8000)):
                if np.sqrt(np.mean(xo[s:s + L] ** 2)) <= 0.02:
                    continue
                sprobes.append(xo[s:s + L].astype(np.float32))
                smeta.append((label, spans, s / 8.0))
        print(f"2b. {len(sprobes)} SELF probes (control) ...", flush=True)
        sbest, spos = searcher.search(sprobes)
        for (label, spans, ms), b, p in zip(smeta, sbest, spos):
            if float(b) < MIN_NCC:
                continue
            nm, boff = searcher.locate(int(p))
            fid = name2fid.get(nm)
            if fid is None:
                continue
            u = vu.uid_at(lookup, UNITS, fid, boff / 8.0, tol_ms=5)
            if u is None:
                continue
            ours_rec.setdefault(label, []).append(int(u))
            truth = uid_at_time(spans, ms)
            if truth is not None:
                self_tot += 1
                self_hits += int(truth == u)
        print(f"   {time.time()-t0:.0f}s — recovery accuracy vs the trace: "
              f"{self_hits}/{self_tot} "
              f"({100.0*self_hits/max(1,self_tot):.1f}%)", flush=True)

    print()
    print("!! The table below is CONFOUNDED and is printed for reference "
          "only.\n"
          "!! `theirs` is not a sample of S4's units, it is the subset our\n"
          "!! searcher could place at NCC>=0.95 after an RMS gate — i.e.\n"
          "!! loud, periodic, sonorant material. `ours` is EVERY unit in the\n"
          "!! render, silence and unvoiced stops included. Any field that\n"
          "!! correlates with voicing or energy will differ no matter what\n"
          "!! the two engines did. Run unit_strat.py for the controlled\n"
          "!! test; this is the same trap that produced the retracted\n"
          "!! \"S4 prefers higher-F0 units\" claim.")
    for label in theirs:
        t = np.array(theirs[label])
        o = np.array(ours.get(label, []))
        if len(t) < 20 or len(o) < 20:
            print(f"{label}: too few units ({len(t)} / {len(o)})")
            continue
        shared = len(set(t.tolist()) & set(o.tolist()))
        print(f"{label}: {len(t)} units recovered from the reference, "
              f"{len(o)} in our render, {shared} UIDs used by BOTH "
              f"({100.0*shared/len(set(t.tolist())):.0f}% of theirs)")
        print(f"{'field':20s} {'theirs':>9s} {'ours':>9s} {'diff':>8s} "
              f"{'p (MWU)':>10s}")
        print("-" * 60)
        res = []
        for f in FIELDS:
            a = UNITS[f][t].astype(float)
            b_ = UNITS[f][o].astype(float)
            if a.std() == 0 and b_.std() == 0:
                continue
            pv = stats.mannwhitneyu(a, b_, alternative="two-sided").pvalue
            res.append((pv, f, a.mean(), b_.mean()))
            print(f"{f:20s} {a.mean():9.2f} {b_.mean():9.2f} "
                  f"{a.mean()-b_.mean():8.2f} {pv:10.2e}")
        bonf = 0.05 / max(1, len(res))
        print(f"\nBonferroni for {len(res)} fields: {bonf:.5f}")
        hits = sorted(r for r in res if r[0] < bonf)
        for pv, f, am, bm in hits:
            print(f"   SURVIVES: {f}  theirs {am:.2f} vs ours {bm:.2f} "
                  f"(diff {am-bm:+.2f}), p={pv:.2e}")
        if not hits:
            print("   nothing survives correction")
        print()
    # Dump BOTH sides. The flat table above is confounded — see unit_strat.py
    # — and the stratified test needs our population, not just theirs.
    json.dump({"theirs": dict(theirs), "ours": dict(ours),
               "ours_rec": dict(ours_rec),
               "self_accuracy": [self_hits, self_tot]},
              open(r"/home/wags/ctmp/nws_direct/populations.json", "w",
                   encoding="utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
