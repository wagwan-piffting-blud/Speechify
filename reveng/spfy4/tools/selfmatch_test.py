"""Do S4 recordings match EACH OTHER better than they match our VDB?

⭐ THE REBASE. Every measurement so far asked "how well does real audio match
OUR voice database?", got 0.87, and no channel mechanism explained it
([[reference_noise_is_not_the_mechanism]] — encoder, filter, input chain,
compression, noise, level and timing are all exhausted).

This asks a question that never mentions our VDB. If S4 played from a
different BUILD of the voice database, then two recordings that both use the
same S4 unit are copies of ONE source and should match each other closely —
even though neither matches ours. Both also went through the same class of
channel, so the channel largely cancels.

    real-vs-real >> real-vs-ourVDB  =>  S4 has its own consistent inventory,
                                        i.e. a rebuilt VDB. The thesis answer,
                                        and the first step to RECREATING it.
    real-vs-real ~= real-vs-ourVDB  =>  0.87 is the instrument's ceiling on
                                        this material and the gap was never a
                                        finding.

## ⚠ INTRA-OFFICE ONLY (user, 2026-08-07)

Speaking rate spans **2.41x across offices**
([[reference_per_office_prosody_profile]]). Pairing two offices compares audio
at different rates and the match is unstable regardless of what units were
used. So the haystack for each probe is built from the SAME office — and
CROSS-OFFICE is used deliberately as a null, which doubles as a direct test of
whether rate really is the blocker.

## ⚠⚠ THE CONFOUND THAT WOULD FAKE A NEGATIVE — the `ours` control

Our VDB is ~2 hours of purpose-built, phonetically balanced inventory. An
office haystack is ~15 minutes of running weather prose. Those are not
comparable search spaces: a given 40 ms window is far likelier to find a match
somewhere in the inventory than to recur in a short sample of other text. So a
low real-vs-real score could be pure haystack coverage and mean nothing.

The control is exact: run the IDENTICAL procedure on OUR OWN RENDERS, which
are known to come from one inventory. Same split, same haystack duration.

    ours-vs-ours ~= real-vs-real  =>  the metric cannot see self-consistency
                                      at this haystack size. Uninformative.
    ours-vs-ours >> real-vs-real  =>  real recordings genuinely lack the
                                      self-consistency our renders have.

## ⚠ The confound that would fake a positive

Two captures of the SAME product share their text almost word for word, so
they would match each other trivially. Files are therefore split into halves by
PRODUCT KEY (office, pil, day) with whole products kept on one side, so no
probe can ever meet another capture of its own product.

Needs NO text, so it runs on all 699 Tom files rather than the 256 with
transcripts.
"""
import argparse
import collections
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

import numpy as np
from scipy import signal as _sig

sys.path.insert(0, str(Path(__file__).resolve().parent))

if hasattr(sys.stdout, "reconfigure"):                # cp1252 chokes on the
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # arrows/marks

import vdb_fast                                              # noqa: E402
import differential as D                                     # noqa: E402

DATA = Path(__file__).resolve().parent.parent / "data"
TOM = Path(r"/home/wags/Documents/Speechify/en-US/tom")
SR, PLEN, HOP, SIL = 8000, 320, 160, 120.0
DECIM = 4


def load8k(p, tmp, i):
    out = tmp / f"{i}.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "quiet", "-i", str(p), "-ac", "1",
                    "-ar", str(SR), str(out)], check=False)
    if not out.exists():
        return None
    with wave.open(str(out), "rb") as f:
        if f.getsampwidth() != 2:
            return None
        return np.frombuffer(f.readframes(f.getnframes()),
                             "<i2").astype(np.int16)


def make_searcher(samples, verbose=False, decim=None):
    """A VdbSearcher over ARBITRARY samples instead of a .vdb file.

    `vdb_index.load` returns (int16, decimated float32, entries); everything
    downstream only needs those three, so the object is built directly rather
    than duplicating the block-FFT precompute.

    ⚠⚠ `decim=1` MAKES THE SEARCH EXACT and is the only safe setting on a
    self-similar haystack. At the default decim=4 the coarse stage ranks
    candidates on 80 decimated samples, where running weather prose produces
    thousands of near-ties, and the true position falls out before the fine
    stage ever scores it. `search_instrument_check.py` measured this against a
    planted needle: at a 0.85 min haystack topk=512 returns **0.3199** where
    truth is **0.9924**, and by 40 min even topk=32768 returns 0.4339. With
    decim=1 the coarse pass IS a full-rate NCC over every position, so topk
    stops mattering. It is the fix, not a bigger topk.
    """
    d = DECIM if decim is None else decim
    s = vdb_fast.VdbSearcher.__new__(vdb_fast.VdbSearcher)
    s.decim, s.nfft, s.plen = d, 1 << 18, PLEN
    s.clen = max(8, PLEN // d)
    s.full = samples.astype(np.int16)
    s.dec = (samples.astype(np.float32) if d == 1 else
             _sig.resample_poly(samples.astype(np.float32), 1,
                                d).astype(np.float32))
    s.entries = []
    s.device = ("cuda" if vdb_fast._HAS_TORCH
                and vdb_fast.torch.cuda.is_available() else "cpu")
    s.verbose = verbose
    s._prep()
    return s


def windows(x, cap):
    P = []
    for a in range(0, max(0, len(x) - PLEN), HOP):
        w = x[a:a + PLEN].astype(np.float32)
        if float(np.sqrt(np.mean(w.astype(np.float64) ** 2))) < SIL:
            continue
        P.append(w)
        if len(P) >= cap:
            break
    return P


def corpus_by_office():
    """Every Tom recording we hold, grouped by office. No text needed."""
    c = sqlite3.connect(DATA / "wayback.sqlite")
    tri = json.load(open(DATA / "wb_triage.json", encoding="utf-8"))
    tom = {os.path.normcase(x["path"]) for x in tri if x["klass"] == "tom"}
    rows = collections.defaultdict(list)
    seen = set()
    for d, path, ts in c.execute("select digest,path,timestamp from files"):
        if not path or os.path.normcase(path) not in tom or d in seen:
            continue
        seen.add(d)
        r = c.execute("select office,pil from captures where digest=? limit 1",
                      (d,)).fetchone()
        if not r or not r[0]:
            continue
        off, pil = r[0], (r[1] or "?")
        rows[off].append({"path": path, "pil": pil, "ts": ts or "",
                          "prod": f"{pil}:{(ts or '')[:8]}"})
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--offices", type=int, default=5)
    ap.add_argument("--per-office", type=int, default=28)
    ap.add_argument("--probe-files", type=int, default=6)
    ap.add_argument("--windows", type=int, default=120)
    # ⚠⚠ topk=24 (the library default) SILENTLY FAILS on a self-similar
    # haystack. At 34 min of renders it gave median 0.264 / 0.5% >=0.90; at
    # topk=512 the SAME probes and haystack give 1.0000 / 91.0%. The coarse
    # pass ranks 4x-decimated 80-sample candidates, and repetitive weather
    # boilerplate produces enough spurious peaks to push the true position out
    # of the top 24 before the fine stage ever sees it. Never use the default
    # here. (The 2-hour VDB is barely affected -- checked across topk 24..1024,
    # medians move <0.012 -- because its units are not near-duplicates.)
    ap.add_argument("--topk", type=int, default=512)
    ap.add_argument("--split", choices=("prod", "pil"), default="prod",
                    help="'prod' splits by pil:day and lets the SAME product "
                         "from another day into the haystack (text repeats); "
                         "'pil' forces different product types on either side")
    ap.add_argument("--no-channel", action="store_true",
                    help="skip LAME 3.92 on the `ours` control -- for showing "
                         "how much of the control's advantage is just the "
                         "missing channel")
    a = ap.parse_args()

    byoff = corpus_by_office()
    ranked = sorted(byoff.items(), key=lambda kv: -len(kv[1]))
    print("Tom files per office: "
          + "  ".join(f"{o}:{len(v)}" for o, v in ranked[:12]))
    picks = [o for o, v in ranked if len(v) >= 12][:a.offices]
    print(f"using {picks}\n")

    tmp = Path(tempfile.mkdtemp(prefix="selfm_"))

    # Render OUR version of every file we have text for, keyed by audio path,
    # so the control uses exactly the same files and split as the real arm.
    import concurrent.futures as cf
    import office_gap as og
    paired = {r["audio"]: r for r in og.corpus()}
    print(f"rendering {len(paired)} files for the `ours` control, 24 workers")

    def rend(it):
        i, (path, r) = it
        p = og.render(r["text"], tmp / f"ours_{i}.wav")
        # ⚠⚠ THE CONTROL MUST GO THROUGH THE CHANNEL TOO. Comparing clean
        # renders against each other while real recordings are compared
        # encoded-vs-encoded is not the same experiment: the SAME audio at a
        # different offset in a file lands on different MP3 frame boundaries
        # and quantises differently, so two encoded copies decorrelate even
        # when their source is identical. Without this the control is
        # guaranteed to beat the real arm for a reason that has nothing to do
        # with S4. Uses the genuine LAME 3.92
        # ([[reference_codec_cannot_reach_the_gap]]).
        if p and not a.no_channel:
            p = D.lame392_chain(p, tmp / f"ours_{i}_ch.wav")
        if not p:
            return path, None
        with wave.open(str(p), "rb") as f:
            if f.getsampwidth() != 2:
                return path, None
            return path, np.frombuffer(f.readframes(f.getnframes()),
                                       "<i2").astype(np.int16)

    oursmap = {}
    with cf.ThreadPoolExecutor(max_workers=24) as ex:
        for path, x in ex.map(rend, list(enumerate(paired.items()))):
            if x is not None:
                oursmap[path] = x
    print(f"  {len(oursmap)} renders available\n")

    print("loading our VDB searcher (the reference everything has used)")
    vdbs = vdb_fast.VdbSearcher(str(TOM / "tom8.vdb"), probe_len=PLEN,
                                verbose=False)

    res = collections.defaultdict(lambda: collections.defaultdict(list))
    foreign = None
    for oi, off in enumerate(picks):
        files = byoff[off][:a.per_office]
        # ⚠⚠ THE SPLIT IS THE WHOLE EXPERIMENT.
        #
        # `prod` = pil:YYYYMMDD, so it only separates captures of the same
        # product on the SAME DAY. CRS re-issues the same product every day
        # with largely the same wording, so a probe from ZFPLOX on Monday can
        # meet ZFPLOX from Tuesday -- near-identical TEXT, hence identical
        # audio, for reasons that have nothing to do with unit-inventory
        # sharing. Once the search was fixed
        # ([[reference_ncc_silence_denominator_bug]]) both `real own` and the
        # `ours` control pinned at 1.0000, which is what that confound looks
        # like at ceiling.
        #
        # `--split pil` puts DIFFERENT PRODUCT TYPES on either side (e.g.
        # probes from ZFP, haystack from CWF). Same office, same voice, same
        # inventory, but the text no longer repeats -- so a high score can
        # only come from shared units.
        key = "pil" if a.split == "pil" else "prod"
        keys = sorted({f[key] for f in files})
        if len(keys) < 2:
            print(f"  {off}: only one {key} value, cannot split; skipped")
            continue
        half = {p: (i % 2) for i, p in enumerate(keys)}
        A = [f for f in files if half[f[key]] == 0]
        B = [f for f in files if half[f[key]] == 1]
        if len(A) < 3 or len(B) < 3:
            print(f"  {off}: too few products to split, skipped")
            continue
        xb = []
        for i, f in enumerate(B):
            x = load8k(f["path"], tmp, f"{off}_b{i}")
            if x is not None:
                xb.append(x)
        if not xb:
            continue
        hay = np.concatenate(xb)
        pa = sorted({f["pil"] for f in A[:a.probe_files]})
        pb = sorted({f["pil"] for f in B})
        print(f"  {off}: haystack {len(hay)/SR/60:.1f} min from {len(xb)} "
              f"files; probing {min(len(A), a.probe_files)} others")
        print(f"    probe pils {pa}  vs  haystack pils {pb}"
              f"{'   <-- OVERLAP' if set(pa) & set(pb) else '   disjoint'}")
        s_own = make_searcher(hay)

        probes, nper = [], []
        for i, f in enumerate(A[:a.probe_files]):
            x = load8k(f["path"], tmp, f"{off}_a{i}")
            if x is None:
                continue
            P = windows(x, a.windows)
            if len(P) >= 20:
                probes.extend(P)
                nper.append(len(P))
        if not probes:
            continue
        Pa = np.asarray(probes)
        v_own, _ = s_own.search(Pa, topk=a.topk, progress=False)
        v_vdb, _ = vdbs.search(Pa, topk=a.topk, progress=False)
        res[off]["own"].extend(np.asarray(v_own, float).tolist())
        res[off]["vdb"].extend(np.asarray(v_vdb, float).tolist())

        # reversed-haystack null: same audio, no longer a unit inventory
        s_rev = make_searcher(hay[::-1].copy())
        v_rev, _ = s_rev.search(Pa, topk=a.topk, progress=False)
        res[off]["reversed"].extend(np.asarray(v_rev, float).tolist())
        del s_rev

        # cross-office null: identical method, WRONG speaking rate
        if foreign is not None:
            v_x, _ = foreign[1].search(Pa, topk=a.topk, progress=False)
            res[off][f"cross({foreign[0]})"].extend(
                np.asarray(v_x, float).tolist())
        # ---- ⚠ THE DECIDING CONTROL: the same procedure on OUR renders ----
        # Same office, same product split, haystack matched in duration. Our
        # renders provably come from one inventory, so whatever score they get
        # is what this metric can detect at this haystack size.
        ob = [x for x in (oursmap.get(f["path"]) for f in B) if x is not None]
        oa = [x for x in (oursmap.get(f["path"]) for f in A[:a.probe_files])
              if x is not None]
        if len(ob) >= 3 and oa:
            s_o = make_searcher(np.concatenate(ob))
            Po = []
            for x in oa:
                Po.extend(windows(x, a.windows))
            if len(Po) >= 20:
                vo, _ = s_o.search(np.asarray(Po), topk=a.topk,
                                   progress=False)
                res[off]["OURS own (control)"].extend(
                    np.asarray(vo, float).tolist())
                vv, _ = vdbs.search(np.asarray(Po), topk=a.topk,
                                    progress=False)
                res[off]["OURS vdb (control)"].extend(
                    np.asarray(vv, float).tolist())
            del s_o
        else:
            print(f"    (no `ours` control for {off}: "
                  f"{len(ob)} haystack / {len(oa)} probe renders)")

        if oi == 0:
            foreign = (off, s_own)      # keep the first office as the foreign
        else:
            del s_own

    print("\n" + "=" * 82)
    print("BEST-MATCH NCC: real-vs-REAL (same office) vs real-vs-OUR VDB")
    print(f"  {'office':<8s}{'arm':<18s}{'n':>7s}{'median':>9s}{'p90':>8s}"
          f"{'>=0.90':>9s}")
    print("-" * 82)
    out = {}
    for off in picks:
        if off not in res:
            continue
        for arm in ("own", "vdb", "OURS own (control)", "OURS vdb (control)",
                    "reversed") + tuple(
                k for k in res[off] if k.startswith("cross")):
            v = np.asarray(res[off].get(arm, []), float)
            if not len(v):
                continue
            out[f"{off}:{arm}"] = {"median": float(np.median(v)),
                                   "p90": float(np.percentile(v, 90)),
                                   "e90": float(100 * (v >= 0.90).mean()),
                                   "n": len(v)}
            print(f"  {off:<8s}{arm:<18s}{len(v):>7d}{np.median(v):>9.4f}"
                  f"{np.percentile(v,90):>8.4f}{100*(v>=0.90).mean():>8.1f}%")
        o = res[off].get("own")
        oc = res[off].get("OURS own (control)")
        if o and oc:
            print(f"  {'':<8s}{'>> real own':<18s}{'':>7s}"
                  f"{np.median(o):>9.4f}   vs OURS own "
                  f"{np.median(oc):>7.4f}   diff "
                  f"{np.median(o)-np.median(oc):+.4f}")
        print()

    print("  ⚠ READ THE CONTROL FIRST.")
    print("    OURS own ~= real own  => the metric cannot see self-consistency")
    print("                             at this haystack size. UNINFORMATIVE.")
    print("    OURS own >> real own  => real recordings genuinely lack the")
    print("                             self-consistency our renders have.")
    print("    reversed is the floor; cross-office tests whether RATE blocks.")
    p = DATA / "selfmatch_test.json"
    p.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(f"\nwrote {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
