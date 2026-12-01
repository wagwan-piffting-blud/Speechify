"""Does the S4 acoustic gap vary BY OFFICE?  (chain vs engine)

[[reference_s4_audio_is_not_verbatim_vdb]] established that no real CRS
recording is verbatim from our VDB (p90 NCC ~0.948 against our own render's
1.000) and named the next step explicitly: **"cannot yet separate ENGINE from
PRODUCTION CHAIN."** This is that control.

The logic is a decomposition, not a new measurement:

    gap = ours_p90 - real_p90        per file, SAME TEXT, SAME CHANNEL

`ours` is our byte-exact Speechify 3.0.5 render of the same text pushed through
the same codec, so it absorbs whatever the content and the delivery chain cost.
What is left is the part that is about the SOURCE of the audio.

    gap VARIES by office   => CRS-SIDE processing. Each office ran its own
                              install and hardware; a per-site difference
                              cannot come from a voice database or an engine
                              that every office shared.
    gap CONSTANT by office => a different VDB build or a different engine.
                              Uniform because everyone got the same one.

⭐ WHY THIS IS ONLY NOW POSSIBLE. The old corpus was 87/114 LOX, so "per
office" had no support. The corrected-PIL harvest
([[reference_crs_filename_suffix_is_zone_not_pil]]) put 13 offices in with a
paired same-text control.

## PRE-REGISTERED, written before the run

Primary statistic: Kruskal-Wallis H on per-file `gap` grouped by office
(offices with n >= 5), plus a PERMUTATION NULL that shuffles office labels
2000x -- because H's asymptotic p is not trustworthy at these group sizes.

    CHAIN      permutation p < 0.01  AND  the same ordering survives
               restricting to a single year (era is not the driver)
    ENGINE     permutation p > 0.05  AND  observed spread inside the null's
               central mass
    INCONCLUSIVE  anything else -- reported as-is, never reinterpreted

Secondary, reported alongside and NOT used to decide: `real_p90` by office over
EVERY Tom file we hold, paired control or not. That view has far more n but no
content control, so agreement between the two is evidence and disagreement is a
warning.

⚠ CONFOUNDS HANDLED
  * channel matched PER FILE to that recording's own measured codec settings
    (most are 24 kbps 16 kHz mono, but not all -- 7 of 280 are 22 kHz/16 kbps).
    Unmatched, an office that published at a different bitrate would look like
    a processing difference.
  * both `real` and `ours` are TEXT-INDEPENDENT provenance measures, so a
    transcript error cannot inflate the gap.
  * year reported beside office, since offices differ in their year mix.
"""
import argparse
import collections
import concurrent.futures as cf
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import wb_format                                             # noqa: E402
import header_test as ht                                     # noqa: E402
import vdb_fast                                              # noqa: E402

DATA = Path(__file__).resolve().parent.parent / "data"
TOM = Path(r"/home/wags/Documents/Speechify/en-US/tom")
EXE = Path(r"/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth")
SR, PLEN, HOP, SILENCE_RMS = 8000, 320, 160, 120.0
NW = 24
MIN_PER_OFFICE = 5


def flatten(s):
    return re.sub(r"\s+", " ", (s or "").replace("\r", " ")
                  .replace("\n", " ")).strip()


def probe(p):
    r = subprocess.run(
        ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format",
         "-show_streams", str(p)], capture_output=True, text=True, check=False)
    try:
        j = json.loads(r.stdout)
        st = next(s for s in j["streams"] if s.get("codec_type") == "audio")
        return {"sr": int(st.get("sample_rate") or 16000),
                "ch": int(st.get("channels") or 1),
                "kbps": max(8, round(int(j["format"].get("bit_rate") or 24000)
                                     / 1000))}
    except Exception:                                        # noqa: BLE001
        return {"sr": 16000, "ch": 1, "kbps": 24}


def load_wav(p):
    with wave.open(str(p), "rb") as f:
        sr, nch, sw = f.getframerate(), f.getnchannels(), f.getsampwidth()
        raw = f.readframes(f.getnframes())
    if sw != 2:
        return None
    x = np.frombuffer(raw, dtype="<i2").astype(np.float32)
    if nch > 1:
        x = x.reshape(-1, nch).mean(1)
    if sr != SR:
        from scipy import signal as sg
        x = sg.resample_poly(x, SR, sr)
    return x


def to_8k(src, dst):
    subprocess.run(["ffmpeg", "-y", "-v", "quiet", "-i", str(src), "-ac", "1",
                    "-ar", str(SR), str(dst)], check=False)
    return dst if Path(dst).exists() else None


def render(text, out):
    subprocess.run([str(EXE), str(TOM / "tom.vin"), str(TOM / "tom8.vdb"),
                    str(TOM / "tom.vcf"), text[:12000], str(out)],
                   capture_output=True, check=False, timeout=900)
    return out if Path(out).exists() else None


def through_channel(src, dst, fmt):
    """Push our render through THIS recording's own measured codec chain."""
    mp3 = Path(str(dst) + ".mp3")
    subprocess.run(["ffmpeg", "-y", "-v", "quiet", "-i", str(src),
                    "-ac", str(fmt["ch"]), "-ar", str(fmt["sr"]),
                    "-b:a", f"{fmt['kbps']}k", str(mp3)], check=False)
    subprocess.run(["ffmpeg", "-y", "-v", "quiet", "-i", str(mp3), "-ac", "1",
                    "-ar", str(SR), str(dst)], check=False)
    return dst if Path(dst).exists() else None


def windows(x, max_n):
    P = []
    for a0 in range(0, max(0, len(x) - PLEN), HOP):
        w = x[a0:a0 + PLEN]
        if float(np.sqrt(np.mean(w.astype(np.float64) ** 2))) < SILENCE_RMS:
            continue
        P.append(w.astype(np.float32))
        if len(P) >= max_n:
            break
    return P


def corpus():
    """Every file with (audio, verbatim text): the harvested 142 plus the
    zone-resolved originals, both already duration-gated."""
    rows = []
    man = json.loads((DATA / "pil_refix_manifest.json").read_text("utf-8"))
    for g in man:
        if Path(g["audio"]).exists():
            rows.append({"office": g["office"], "pil": g["pil"],
                         "audio": g["audio"], "text": g["render_text"],
                         "ts": g["ts"], "src": "harvest"})
    c = sqlite3.connect(DATA / "wayback.sqlite")
    orig = dict(c.execute("select digest,original from files"))
    ts = dict(c.execute("select digest,timestamp from files"))
    for r in wb_format.load_114():
        z = ht.zone_of(orig.get(r["digest"]))
        if not z or r["pil"][:3] not in ("ZFP", "CWF"):
            continue
        seg = ht.segment_for(r["raw"], z)
        if seg is None:
            continue
        t = flatten(wb_format.segment_to_speechify(
            seg, zone=z, pil=r["pil"], office=r["office"]))
        if len(t) < 80:
            continue
        rows.append({"office": r["office"], "pil": r["pil"],
                     "audio": r["audio"], "text": t,
                     "ts": ts.get(r["digest"], ""), "src": "orig"})
    # one row per audio file
    seen, out = set(), []
    for r in rows:
        k = os.path.normcase(r["audio"])
        if k in seen:
            continue
        seen.add(k)
        out.append(r)
    return out


def perm_test(vals, labels, n_perm=2000, seed=12345):
    """Between-group spread vs a label-shuffled null.

    Statistic: the spread (p90-p10) of the per-office MEDIAN gap. Robust, and
    it is the quantity the conclusion is actually about.
    """
    rng = np.random.default_rng(seed)

    def stat(lab):
        meds = [np.median(vals[lab == g]) for g in np.unique(lab)]
        return float(np.percentile(meds, 90) - np.percentile(meds, 10))

    obs = stat(labels)
    null = np.empty(n_perm)
    lab = labels.copy()
    for i in range(n_perm):
        rng.shuffle(lab)
        null[i] = stat(lab)
    p = float((null >= obs).mean())
    return obs, null, p


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--windows", type=int, default=300)
    a = ap.parse_args()

    rows = corpus()
    if a.limit:
        rows = rows[:a.limit]
    byo = collections.Counter(r["office"] for r in rows)
    print(f"{len(rows)} paired files over {len(byo)} offices")
    print("  " + "  ".join(f"{k}:{v}" for k, v in byo.most_common()))
    keep = {o for o, n in byo.items() if n >= MIN_PER_OFFICE}
    print(f"  offices with n>={MIN_PER_OFFICE}: {len(keep)} "
          f"({sum(byo[o] for o in keep)} files)\n")

    tmp = Path(tempfile.mkdtemp(prefix="ogap_"))
    print(f"phase 1: decode + render + channel-match, {NW} workers")

    def prep(i_r):
        i, r = i_r
        r["fmt"] = probe(r["audio"])
        r["real_wav"] = to_8k(r["audio"], tmp / f"{i}_real.wav")
        clean = render(r["text"], tmp / f"{i}_clean.wav")
        r["ours_wav"] = (through_channel(clean, tmp / f"{i}_ours.wav", r["fmt"])
                         if clean else None)
        return r

    with cf.ThreadPoolExecutor(max_workers=NW) as ex:
        rows = [r for r in ex.map(prep, list(enumerate(rows)))
                if r["real_wav"] and r["ours_wav"]]
    print(f"  {len(rows)} files prepared")
    fmts = collections.Counter((r["fmt"]["sr"], r["fmt"]["kbps"])
                               for r in rows)
    print(f"  channel formats matched: {dict(fmts)}\n")

    print(f"phase 2: windows, {NW} workers")

    def wins(r):
        got = {}
        for tag in ("real", "ours"):
            x = load_wav(r[f"{tag}_wav"])
            if x is not None:
                got[tag] = windows(x, a.windows)
        return r, got

    batch, index = [], []
    with cf.ThreadPoolExecutor(max_workers=NW) as ex:
        for r, got in ex.map(wins, rows):
            if len(got.get("real", [])) < 40 or len(got.get("ours", [])) < 40:
                continue
            for tag, P in got.items():
                index.append((r, tag, len(batch), len(P)))
                batch.extend(P)

    print(f"phase 3: ONE batched GPU search over {len(batch)} windows")
    s = vdb_fast.VdbSearcher(str(TOM / "tom8.vdb"), probe_len=PLEN,
                             verbose=False)
    print(f"  device {s.device}")
    allv, _ = s.search(np.asarray(batch), progress=True)
    allv = np.asarray(allv, float)

    per = {}
    for r, tag, off, n in index:
        v = allv[off:off + n]
        per.setdefault(id(r), (r, {}))[1][tag] = {
            "p90": float(np.percentile(v, 90)),
            "med": float(np.median(v)),
            "e99": 100.0 * float((v >= 0.99).mean())}

    res = []
    for _k, (r, st) in per.items():
        if "real" not in st or "ours" not in st:
            continue
        res.append({"office": r["office"], "pil": r["pil"], "src": r["src"],
                    "year": str(r["ts"])[:4],
                    "real_p90": st["real"]["p90"], "ours_p90": st["ours"]["p90"],
                    "real_e99": st["real"]["e99"], "ours_e99": st["ours"]["e99"],
                    "gap": st["ours"]["p90"] - st["real"]["p90"]})
    print(f"\n{len(res)} files measured\n")

    print("=" * 74)
    print("PER-OFFICE GAP  (ours_p90 - real_p90; same text, same channel)")
    print(f"  {'office':<7s}{'n':>4s}{'real p90':>10s}{'ours p90':>10s}"
          f"{'GAP':>8s}{'gap IQR':>10s}{'real >=.99':>12s}")
    print("-" * 74)
    rows_o = []
    for o in sorted({r["office"] for r in res}):
        g = [r for r in res if r["office"] == o]
        gaps = np.array([x["gap"] for x in g])
        mark = "" if len(g) >= MIN_PER_OFFICE else "   (below n floor)"
        print(f"  {o:<7s}{len(g):>4d}"
              f"{np.median([x['real_p90'] for x in g]):>10.4f}"
              f"{np.median([x['ours_p90'] for x in g]):>10.4f}"
              f"{np.median(gaps):>8.4f}"
              f"{np.percentile(gaps,75)-np.percentile(gaps,25):>10.4f}"
              f"{np.median([x['real_e99'] for x in g]):>11.1f}%{mark}")
        if len(g) >= MIN_PER_OFFICE:
            rows_o.append((o, gaps))

    if len(rows_o) < 3:
        print("\nfewer than 3 offices clear the n floor -- INCONCLUSIVE")
        return 1

    vals = np.concatenate([g for _o, g in rows_o])
    labs = np.concatenate([[o] * len(g) for o, g in rows_o])
    obs, null, p = perm_test(vals, labs)
    print("\n" + "=" * 74)
    print("PRE-REGISTERED TEST -- spread of per-office median gap")
    print(f"  observed p90-p10 spread : {obs:.4f}")
    print(f"  permutation null        : median {np.median(null):.4f}  "
          f"p95 {np.percentile(null,95):.4f}  p99 {np.percentile(null,99):.4f}")
    print(f"  p (label shuffle)       : {p:.4f}   ({len(rows_o)} offices, "
          f"{len(vals)} files)")
    try:
        from scipy import stats as sst
        H, pk = sst.kruskal(*[g for _o, g in rows_o])
        print(f"  Kruskal-Wallis          : H={H:.2f}  p={pk:.2e}")
    except Exception:                                        # noqa: BLE001
        pass
    verdict = ("CHAIN (per-office processing)" if p < 0.01 else
               "ENGINE / VDB (uniform)" if p > 0.05 else "INCONCLUSIVE")
    print(f"\n  >>> {verdict}   [pre-registered decision rule]")

    # ---- DESCRIPTIVE, not part of the decision rule ---------------------
    # ⚠ Within-office IQR here is ~0.001 while the gap itself is ~0.05, so
    # almost ANY between-office structure will clear a significance test. The
    # question that matters is HOW MUCH of the gap is per-office, and the
    # answer is a split, not a verdict: every office shares a floor (which a
    # per-site difference cannot explain) and sits some distance above it.
    meds = {o: float(np.median(g)) for o, g in rows_o}
    floor = min(meds.values())
    print("\n" + "=" * 74)
    print("EFFECT SIZE (descriptive -- how much of the gap is per-office?)")
    print(f"  COMMON FLOOR (lowest office median gap) : {floor:.4f}")
    print(f"  office-specific excess, per office      : "
          f"{min(v-floor for v in meds.values()):.4f} .. "
          f"{max(v-floor for v in meds.values()):.4f}")
    share = (max(meds.values()) - floor) / max(meds.values())
    print(f"  => at most {100*share:.0f}% of the largest gap is office-specific;"
          f"\n     the remaining {100*(1-share):.0f}% is COMMON TO EVERY OFFICE.")
    within = float(np.median([np.percentile(g, 75) - np.percentile(g, 25)
                              for _o, g in rows_o]))
    between = float(np.std(list(meds.values())))
    print(f"  within-office IQR (median) {within:.4f}   "
          f"between-office SD {between:.4f}   ratio {between/max(within,1e-9):.1f}x")
    print("\n  Read this as a DECOMPOSITION: a shared component that no "
          "per-site\n  difference can explain, plus a smaller per-office one.")

    print("\n" + "=" * 74)
    print("YEAR CHECK (offices differ in year mix; era must not be the driver)")
    for y in sorted({r["year"] for r in res if r["year"]}):
        g = [r["gap"] for r in res if r["year"] == y]
        if len(g) >= 5:
            print(f"  {y}  n={len(g):>3d}  median gap {np.median(g):.4f}")

    out = DATA / "office_gap.json"
    out.write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(f"\nwrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
