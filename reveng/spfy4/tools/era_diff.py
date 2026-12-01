"""Mass S3-era vs S4-era vs spfy comparison, channel held constant.

Every prior S4 comparison judged an off-air recording against clean synth, so
the broadcast chain was silently charged to the engine. The corpus holds 402
Tom files from 1999-2007 -- Speechify 3.x, i.e. OUR engine, through the same
kind of chain. Matching wording across the two eras gives:

    s3 vs s4    the ENGINE delta   (chain roughly constant)
    ours vs s3  the CHANNEL delta  (engine constant)

F0 note: dio/stonemask on off-air material octave-errors badly (we measured
62 Hz and 198 Hz medians for Tom, both impossible). Rather than post-filter,
the search is constrained to this speaker's measured range -- 1.9M pooled
voiced frames across both corpora put Tom at p1=59 / p50=110 / p99=185 Hz
(see reveng/spfy4/tools/f0_range_compare.py) -- so f0_floor/ceil are set to
75/200. That removes halving and doubling without clipping any real excursion.

  python era_diff.py [--limit N] [--workers 20] [--stage all|slice|measure]
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import subprocess
import sys
import wave
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

import numpy as np
from tqdm import tqdm

# pyworld is imported lazily inside measure(): build_pairs() needs only
# sqlite3+re, and era_ecapa.py runs from a separate venv that has torch and
# speechbrain but no pyworld.

ROOT = Path(r"/home/wags/Documents/Speechify")
DB = ROOT / "reveng/spfy4/data/corpus.db"
WORK = Path(r"/home/wags/ctmp/era_diff")
DUMPWAV = ROOT / "bin" / "spfy_dumpwav.exe"

F0_FLOOR, F0_CEIL = 75.0, 200.0
PAD_MS = 80
SR = 8000
WIN = 160
VAD_DB = -34.0


def norm(t):
    return re.sub(r"\s+", " ", re.sub(r"[^a-z ]", " ", t.lower())).strip()


# ---------------------------------------------------------------- pair build

def build_pairs(limit):
    db = sqlite3.connect(DB)
    rows = db.execute("""
        select c.text, c.year, c.id, c.start_ms, c.dur_ms, c.audio_path,
               q.fit_listen, q.tier_listen
          from cues c left join file_quality q on q.audio_path=c.audio_path
         where c.speaker='Tom' and c.year is not null
           and c.dur_ms between 1000 and 6000
    """).fetchall()
    early, late = {}, {}
    for t, y, i, s, d, ap, fl, tier in rows:
        k = norm(t)
        if len(k) < 15:
            continue
        rec = ((fl or 0), i, y, s, d, ap, t, tier or "?")
        tgt = early if y <= 2007 else late
        if k not in tgt or rec[0] > tgt[k][0]:
            tgt[k] = rec
    pairs = []
    for k in early:
        if k in late:
            pairs.append({"key": k, "early": early[k], "late": late[k]})
    pairs.sort(key=lambda p: -min(p["early"][0], p["late"][0]))
    if limit:
        pairs = pairs[:limit]
    return pairs


def slice_one(job):
    src, start_ms, dur_ms, dst = job
    if Path(dst).exists():
        return True
    r = subprocess.run(
        ["ffmpeg", "-y", "-v", "error",
         "-ss", f"{max(0, start_ms - PAD_MS)/1000:.3f}",
         "-t", f"{(dur_ms + 2*PAD_MS)/1000:.3f}",
         "-i", str(src), "-ac", "1", "-ar", str(SR), str(dst)],
        capture_output=True, timeout=180)
    return r.returncode == 0 and Path(dst).exists()


# ---------------------------------------------------------------- measuring

def read_wav(p):
    with wave.open(str(p), "rb") as w:
        sr = w.getframerate()
        x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    return x.astype(np.float64) / 32768.0, sr


def measure(path):
    import pyworld as pw
    p = Path(path)
    if not p.exists():
        return None
    try:
        x, sr = read_wav(p)
    except Exception:
        return None
    if x.size < int(0.2 * sr):
        return None

    f0, t = pw.dio(x, sr, f0_floor=F0_FLOOR, f0_ceil=F0_CEIL,
                   frame_period=5.0)
    f0 = pw.stonemask(x, f0, t, sr)
    v = f0[f0 > 0]
    if v.size < 15:
        return None
    med = float(np.median(v))
    per = 1.0 / v

    # speech-active span (file length is contaminated by slice padding)
    n = (len(x) // WIN) * WIN
    fr = x[:n].reshape(-1, WIN)
    rms = np.sqrt((fr ** 2).mean(axis=1) + 1e-12)
    db = 20 * np.log10(rms / rms.max())
    act = np.where(db > VAD_DB)[0]
    span = (act[-1] - act[0] + 1) * WIN / sr if act.size else len(x) / sr

    idx = np.where(f0 > 0)[0]
    slope = float(np.polyfit(idx * 0.005, f0[idx], 1)[0]) if idx.size > 5 else np.nan

    nfft, hop = 512, 256
    frames = np.array([x[i:i + nfft] * np.hanning(nfft)
                       for i in range(0, max(1, len(x) - nfft), hop)])
    tilt = np.nan
    nf = np.nan
    if frames.size:
        mag = np.abs(np.fft.rfft(frames, axis=1)).mean(axis=0)
        fq = np.fft.rfftfreq(nfft, 1.0 / sr)
        band = (fq >= 300) & (fq <= 3500)
        tilt = float(np.polyfit(fq[band] / 1000.0,
                                20 * np.log10(mag[band] + 1e-12), 1)[0])
        fe = 20 * np.log10(np.sqrt((frames ** 2).mean(axis=1)) + 1e-12)
        nf = float(np.percentile(fe, 5) - np.percentile(fe, 95))

    return dict(
        span=span, voiced=100.0 * v.size / f0.size,
        med=med,
        iqr=float(np.percentile(v, 75) - np.percentile(v, 25)),
        p5=float(np.percentile(v, 5)), p95=float(np.percentile(v, 95)),
        acc=12.0 * np.log2(float(np.percentile(v, 95)) / med),
        jit=100.0 * float(np.abs(np.diff(per)).mean() / per.mean()),
        decl=slope, tilt=tilt, nf=nf,
    )


def _job(t):
    tag, path = t
    return tag, measure(path)


# ---------------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=20)
    args = ap.parse_args()

    WORK.mkdir(parents=True, exist_ok=True)
    clips = WORK / "clips"
    clips.mkdir(exist_ok=True)

    pairs = build_pairs(args.limit)
    print(f"matched wording pairs (Tom, both eras): {len(pairs)}")

    # ---- slice both eras
    jobs = []
    for n, pr in enumerate(pairs):
        for side in ("early", "late"):
            _, _, _, s, d, ap_, _, _ = pr[side]
            jobs.append((ap_, s, d, str(clips / f"{n:04d}_{side}.wav")))
    ok = 0
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        for r in tqdm(ex.map(slice_one, jobs), total=len(jobs), desc="slice"):
            ok += bool(r)
    print(f"  sliced {ok}/{len(jobs)}")

    # ---- render ours (batch client: one process, lock-step)
    todo = [(n, pr["early"][6]) for n, pr in enumerate(pairs)
            if not (clips / f"{n:04d}_ours.wav").exists()]
    if todo:
        print(f"rendering {len(todo)} phrases with spfy engine ...")
        proc = subprocess.Popen([str(DUMPWAV), "--batch", str(clips)],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, text=True, bufsize=1)
        for n, text in tqdm(todo, desc="render"):
            t = text.replace("\t", " ").replace("\r", " ").replace("\n", " ")
            try:
                proc.stdin.write(f"{n:04d}_ours\t{t}\n")
                proc.stdin.flush()
                while True:
                    line = proc.stdout.readline()
                    if not line or line.strip().startswith("DONE "):
                        break
            except OSError:
                break
        try:
            proc.stdin.close()
            proc.wait(timeout=60)
        except Exception:
            proc.kill()

    # ---- measure everything
    tasks = []
    for n in range(len(pairs)):
        for side in ("early", "late", "ours"):
            tasks.append(((n, side), str(clips / f"{n:04d}_{side}.wav")))
    res = {}
    with ProcessPoolExecutor(max_workers=args.workers) as ex:
        for tag, m in tqdm(ex.map(_job, tasks, chunksize=8),
                           total=len(tasks), desc="measure"):
            if m:
                res[tag] = m

    # keep only triples where all three measured
    keep = [n for n in range(len(pairs))
            if all((n, s) in res for s in ("early", "late", "ours"))]
    print(f"\ncomplete triples: {len(keep)} of {len(pairs)}")
    if not keep:
        return 1

    FIELDS = ["span", "med", "iqr", "p5", "p95", "acc", "jit", "decl",
              "tilt", "nf", "voiced"]
    LABEL = {"early": "s3_offair", "late": "s4_offair", "ours": "ours"}

    print(f"\n{'metric':>8} {'ours':>10} {'s3_offair':>11} {'s4_offair':>11}"
          f" | {'s4-s3 (ENGINE)':>16} {'s3-ours (CHANNEL)':>18}")
    print("-" * 82)
    out = {}
    for f in FIELDS:
        vals = {s: np.array([res[(n, s)][f] for n in keep], dtype=float)
                for s in ("ours", "early", "late")}
        for s in vals:
            vals[s] = vals[s][~np.isnan(vals[s])]
        m = {s: float(np.median(vals[s])) for s in vals}
        d_eng = np.array([res[(n, "late")][f] - res[(n, "early")][f]
                          for n in keep], dtype=float)
        d_eng = d_eng[~np.isnan(d_eng)]
        d_chan = np.array([res[(n, "early")][f] - res[(n, "ours")][f]
                           for n in keep], dtype=float)
        d_chan = d_chan[~np.isnan(d_chan)]
        # effect size: median paired delta / IQR of that delta
        def eff(d):
            iqr = np.percentile(d, 75) - np.percentile(d, 25)
            return float(np.median(d) / iqr) if iqr > 1e-9 else float("nan")
        print(f"{f:>8} {m['ours']:>10.2f} {m['early']:>11.2f} "
              f"{m['late']:>11.2f} | {np.median(d_eng):>9.2f} "
              f"(e={eff(d_eng):+.2f}) {np.median(d_chan):>10.2f} "
              f"(e={eff(d_chan):+.2f})")
        out[f] = {"ours": m["ours"], "s3": m["early"], "s4": m["late"],
                  "engine_delta": float(np.median(d_eng)),
                  "channel_delta": float(np.median(d_chan)),
                  "engine_effect": eff(d_eng), "channel_effect": eff(d_chan)}

    (WORK / "era_diff.json").write_text(json.dumps(
        {"n_triples": len(keep), "metrics": out}, indent=2))
    print(f"\nn={len(keep)} triples. e = median delta / IQR of delta "
          f"(|e|<0.3 is a weak effect).")
    print(f"written {WORK / 'era_diff.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
