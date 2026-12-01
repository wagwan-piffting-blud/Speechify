"""A BROAD paired differential: real CRS audio vs our render of the same text.

Every measurement so far chased one channel hypothesis at a time -- codec,
sample rate, filter, timing -- and each came back "partial". That is what
testing guesses serially looks like. This inverts it: measure a wide battery on
both sides of 202 PAIRED files and rank by effect size, so the data says where
the difference lives.

⭐ THE CONTROL IS NOW CORRECT. `ours` is pushed through the GENUINE LAME 3.92
binary the recordings were made with ([[reference_codec_cannot_reach_the_gap]]),
not modern LAME. Any feature that still separates has already survived the real
codec.

## Three families, and the third is new

  SIGNAL      LTAS shape, tilt, centroid, HF share, flatness, ZCR, and
              SHORT-TERM LEVEL VARIANCE -- which is the direct AGC/compression
              detector that the LTI test structurally could not provide.
  TIMING      speech fraction, pause count and length, F0 location and spread.
  PROVENANCE  ⭐ not signal quality but SELECTION. Consecutive 20 ms windows
              are searched against the VDB; if the same unit is playing, the
              matched position should advance by exactly one hop. The rate at
              which it does -- and the RUN LENGTHS of unbroken advance -- says
              how long the audio stays inside one VDB unit.

Why PROVENANCE matters most: it is about WHICH units were used, is robust to
codec degradation (a wrong-but-close match still lands in the right place), and
is the one family that speaks to the thesis rather than the channel. If S4
emitted our units in our order, run structure matches; if it selected
differently, the run-length distribution separates even when NCC does not.

⚠ Paired throughout: every statistic is a within-file difference, so per-file
content never enters the comparison.
"""
import argparse
import collections
import concurrent.futures as cf
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import office_gap as og                                      # noqa: E402
import vdb_fast                                              # noqa: E402

DATA = Path(__file__).resolve().parent.parent / "data"
TOM = Path(r"/home/wags/Documents/Speechify/en-US/tom")
LAME392 = Path(r"/home/wags/Documents/Speechify/examples/lame.exe")
SR, PLEN, HOP = 8000, 320, 160
NW = 24
SIL_RMS = 120.0


def lame392_chain(src, dst):
    """Our render through the ACTUAL encoder the recordings used."""
    mp3 = Path(f"{dst}.392.mp3")
    subprocess.run([str(LAME392), "-b", "24", "-m", "m", "--resample", "16",
                    "--quiet", str(src), str(mp3)],
                   capture_output=True, check=False)
    if not mp3.exists() or mp3.stat().st_size < 512:
        return None
    subprocess.run(["ffmpeg", "-y", "-v", "quiet", "-i", str(mp3), "-ac", "1",
                    "-ar", str(SR), str(dst)], check=False)
    return dst if Path(dst).exists() else None


def frames(x, n=320, hop=160):
    for i in range(0, max(0, len(x) - n), hop):
        yield x[i:i + n]


def f0_of(w, lo=60, hi=300):
    """Autocorrelation F0. Deliberately simple -- we need a location and a
    spread per file, not a contour."""
    w = w - w.mean()
    if np.sqrt(np.mean(w ** 2)) < SIL_RMS:
        return None
    a = np.correlate(w, w, "full")[len(w) - 1:]
    if a[0] <= 0:
        return None
    a = a / a[0]
    i0, i1 = int(SR / hi), min(int(SR / lo), len(a) - 1)
    if i1 <= i0:
        return None
    k = int(np.argmax(a[i0:i1])) + i0
    return SR / k if a[k] > 0.3 else None


def signal_feats(x):
    f = {}
    sp = np.array([w for w in frames(x)
                   if np.sqrt(np.mean(w.astype(np.float64) ** 2)) >= SIL_RMS])
    allf = np.array(list(frames(x)))
    if not len(sp) or not len(allf):
        return None
    r = np.sqrt(np.mean(sp.astype(np.float64) ** 2, axis=1))
    f["rms_db"] = float(20 * np.log10(np.mean(r) + 1e-9))
    f["crest_db"] = float(20 * np.log10(np.abs(x).max() / (np.mean(r) + 1e-9)
                                        + 1e-9))
    # ⭐ AGC / compression detector: how much does the short-term level move?
    f["level_sd_db"] = float(np.std(20 * np.log10(r + 1e-9)))
    f["level_iqr_db"] = float(np.percentile(20 * np.log10(r + 1e-9), 75)
                              - np.percentile(20 * np.log10(r + 1e-9), 25))
    win = np.hanning(320)
    P = np.abs(np.fft.rfft(sp * win, axis=1)) ** 2
    fr = np.fft.rfftfreq(320, 1 / SR)
    m = P.mean(0) + 1e-12
    f["centroid_hz"] = float((m * fr).sum() / m.sum())
    f["hf_ratio"] = float(m[fr > 3000].sum() / m.sum())
    f["lf_ratio"] = float(m[fr < 500].sum() / m.sum())
    cum = np.cumsum(m) / m.sum()
    f["rolloff95_hz"] = float(fr[np.searchsorted(cum, 0.95)])
    f["flatness"] = float(np.exp(np.mean(np.log(m))) / np.mean(m))
    band = (fr > 300) & (fr < 3800)
    f["tilt_db_per_khz"] = float(
        np.polyfit(fr[band] / 1000.0, 10 * np.log10(m[band]), 1)[0])
    f["zcr"] = float(np.mean(np.abs(np.diff(np.sign(sp), axis=1)) > 0))
    # timing
    voiced = np.sqrt(np.mean(allf.astype(np.float64) ** 2, axis=1)) >= SIL_RMS
    f["speech_frac"] = float(voiced.mean())
    runs, cur = [], 0
    for v in voiced:
        if v:
            if cur:
                runs.append(cur)
            cur = 0
        else:
            cur += 1
    if cur:
        runs.append(cur)
    gaps = [r * HOP / SR * 1000 for r in runs if r * HOP / SR * 1000 >= 80]
    f["n_pauses_per_min"] = float(len(gaps) / (len(x) / SR / 60 + 1e-9))
    f["pause_ms_med"] = float(np.median(gaps)) if gaps else 0.0
    fs = [v for v in (f0_of(w) for w in sp) if v]
    f["f0_med"] = float(np.median(fs)) if fs else 0.0
    f["f0_iqr"] = float(np.percentile(fs, 75) - np.percentile(fs, 25)) if fs else 0.0
    f["f0_voiced_frac"] = float(len(fs) / max(1, len(sp)))
    return f


def provenance_feats(vals, poss):
    """⭐ Selection, not quality. If one VDB unit keeps playing, the matched
    position advances by exactly one HOP between consecutive windows."""
    f = {}
    v = np.asarray(vals, float)
    p = np.asarray(poss, np.int64)
    f["ncc_med"] = float(np.median(v))
    f["ncc_p90"] = float(np.percentile(v, 90))
    f["ncc_e99"] = float(100 * (v >= 0.99).mean())
    f["ncc_e90"] = float(100 * (v >= 0.90).mean())
    if len(p) < 3:
        return f
    d = np.diff(p)
    cont = np.abs(d - HOP) <= 40           # advanced by one hop, +/- 5 ms
    f["continuity_rate"] = float(cont.mean())
    runs, cur = [], 1
    for c in cont:
        if c:
            cur += 1
        else:
            runs.append(cur)
            cur = 1
    runs.append(cur)
    f["run_len_mean"] = float(np.mean(runs))
    f["run_len_med"] = float(np.median(runs))
    f["runs_per_sec"] = float(len(runs) / (len(p) * HOP / SR + 1e-9))
    f["jump_abs_med"] = float(np.median(np.abs(d[~cont]))) if (~cont).any() else 0.0
    f["distinct_pos_frac"] = float(len(np.unique(p // 8000)) / max(1, len(p)))
    return f


def continuity_by_ncc(vals, poss, edges=(0.80, 0.90, 0.95, 0.99, 1.01)):
    """⚠ THE CONFOUND KILLER.

    A low NCC means the best match is unreliable, so positions scatter and
    continuity collapses -- for reasons that have nothing to do with which
    units were selected. Raw `continuity_rate` therefore cannot distinguish
    "S4 chose different units" from "the match is noisier".

    So: bin consecutive window PAIRS by the weaker of their two NCCs, and
    report continuity within each bin. Comparing real and ours inside the SAME
    bin holds match quality fixed. If real still trails at equal NCC, the
    difference is about selection; if the curves coincide, the raw gap was
    only match quality.
    """
    v = np.asarray(vals, float)
    p = np.asarray(poss, np.int64)
    if len(p) < 3:
        return {}
    cont = np.abs(np.diff(p) - HOP) <= 40
    q = np.minimum(v[:-1], v[1:])
    out = {}
    for i in range(len(edges) - 1):
        m = (q >= edges[i]) & (q < edges[i + 1])
        if m.sum() >= 5:
            out[f"{edges[i]:.2f}"] = (float(cont[m].mean()), int(m.sum()))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--windows", type=int, default=400)
    a = ap.parse_args()

    rows = og.corpus()
    if a.limit:
        rows = rows[:a.limit]
    print(f"{len(rows)} paired files; `ours` goes through the GENUINE "
          f"LAME 3.92 chain")
    tmp = Path(tempfile.mkdtemp(prefix="diff_"))

    def prep(i_r):
        i, r = i_r
        r["real_wav"] = og.to_8k(r["audio"], tmp / f"{i}_real.wav")
        clean = og.render(r["text"], tmp / f"{i}_clean.wav")
        r["ours_wav"] = lame392_chain(clean, tmp / f"{i}_ours.wav") if clean else None
        return r

    print(f"phase 1: decode + render + LAME 3.92, {NW} workers")
    with cf.ThreadPoolExecutor(max_workers=NW) as ex:
        rows = [r for r in ex.map(prep, list(enumerate(rows)))
                if r["real_wav"] and r["ours_wav"]]
    print(f"  {len(rows)} prepared")

    batch, index = [], []
    sig = {}
    for r in rows:
        for tag in ("real", "ours"):
            x = og.load_wav(r[f"{tag}_wav"])
            if x is None:
                continue
            sf = signal_feats(x)
            if sf is None:
                continue
            sig[(id(r), tag)] = sf
            P, keep = [], []
            for a0 in range(0, max(0, len(x) - PLEN), HOP):
                w = x[a0:a0 + PLEN]
                P.append(w.astype(np.float32))
                keep.append(np.sqrt(np.mean(w.astype(np.float64) ** 2))
                            >= SIL_RMS)
                if len(P) >= a.windows:
                    break
            if len(P) < 40:
                continue
            index.append((r, tag, len(batch), len(P), np.array(keep)))
            batch.extend(P)

    print(f"phase 2: ONE batched GPU search over {len(batch)} windows")
    s = vdb_fast.VdbSearcher(str(TOM / "tom8.vdb"), probe_len=PLEN,
                             verbose=False)
    v, pos = s.search(np.asarray(batch), progress=False)

    prov = {}
    strat = {"real": collections.defaultdict(lambda: [0, 0]),
             "ours": collections.defaultdict(lambda: [0, 0])}
    for r, tag, off, n, keep in index:
        vv, pp = v[off:off + n], pos[off:off + n]
        # ⚠ continuity must be measured on CONSECUTIVE windows, so silence is
        # kept in the sequence and only excluded from the NCC statistics.
        f = provenance_feats(vv[keep] if keep.any() else vv, pp)
        prov[(id(r), tag)] = f
        for b, (rate, cnt) in continuity_by_ncc(vv, pp).items():
            strat[tag][b][0] += rate * cnt
            strat[tag][b][1] += cnt

    feats = collections.defaultdict(dict)
    for k, d in sig.items():
        feats[k].update(d)
    for k, d in prov.items():
        feats[k].update(d)

    pairs = [r for r in rows
             if (id(r), "real") in feats and (id(r), "ours") in feats]
    print(f"  {len(pairs)} files with both arms\n")
    names = sorted(set(feats[(id(pairs[0]), "real")]))

    out = []
    for nm in names:
        rl = np.array([feats[(id(r), "real")].get(nm, np.nan) for r in pairs])
        ou = np.array([feats[(id(r), "ours")].get(nm, np.nan) for r in pairs])
        m = np.isfinite(rl) & np.isfinite(ou)
        if m.sum() < 20:
            continue
        d = rl[m] - ou[m]
        mad = np.median(np.abs(d - np.median(d))) * 1.4826
        eff = float(np.median(d) / mad) if mad > 1e-12 else 0.0
        try:
            from scipy import stats as sst
            p = float(sst.wilcoxon(rl[m], ou[m]).pvalue)
        except Exception:                                    # noqa: BLE001
            p = float("nan")
        out.append({"feat": nm, "real": float(np.median(rl[m])),
                    "ours": float(np.median(ou[m])),
                    "diff": float(np.median(d)), "effect": eff, "p": p,
                    "n": int(m.sum())})

    out.sort(key=lambda r: -abs(r["effect"]))
    print("=" * 86)
    print("PAIRED DIFFERENTIAL, ranked by robust effect size "
          "(median diff / MAD of diff)")
    print(f"  {'feature':<22s}{'real':>12s}{'ours':>12s}{'diff':>12s}"
          f"{'effect':>9s}{'p':>11s}")
    print("-" * 86)
    for r in out:
        fam = ("PROV " if r["feat"].startswith(("ncc", "continuity", "run",
                                                "jump", "distinct"))
               else "SIG  ")
        print(f"  {fam}{r['feat']:<17s}{r['real']:>12.4f}{r['ours']:>12.4f}"
              f"{r['diff']:>12.4f}{r['effect']:>9.2f}{r['p']:>11.2e}")

    print("\n  |effect| < 0.5 means the two are essentially the SAME on that "
          "axis,\n  which is as informative as a large one.")

    print("\n" + "=" * 86)
    print("⚠ CONFOUND CONTROL -- continuity WITHIN matched NCC bins")
    print("  (raw continuity_rate cannot separate 'different units' from"
          " 'noisier match')")
    print(f"  {'min NCC of pair':<18s}{'real cont':>12s}{'n':>9s}"
          f"{'ours cont':>12s}{'n':>9s}{'gap':>9s}")
    print("-" * 86)
    for b in sorted(set(strat["real"]) | set(strat["ours"])):
        rs, ru = strat["real"].get(b), strat["ours"].get(b)
        rr = rs[0] / rs[1] if rs and rs[1] else float("nan")
        oo = ru[0] / ru[1] if ru and ru[1] else float("nan")
        print(f"  >= {b:<15s}{rr:>12.3f}{(rs[1] if rs else 0):>9d}"
              f"{oo:>12.3f}{(ru[1] if ru else 0):>9d}{rr-oo:>9.3f}")
    print("\n  READ: if the gap VANISHES at high NCC, the raw continuity"
          " difference was\n        match quality. If it PERSISTS, S4's audio"
          " genuinely stays inside\n        one VDB unit for less time --"
          " a SELECTION difference.")
    p = DATA / "differential.json"
    p.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(f"\nwrote {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
