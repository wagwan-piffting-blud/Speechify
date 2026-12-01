#!/usr/bin/env python3
"""
Step 3 — Reference-clip slicing (the core deliverable).

For each target in corpus.db (auto-mined cue clusters + seed phrases), slice
the exact audio span of each [Tom] occurrence with ffmpeg, energy-trim, and
keep the N cleanest as 16 kHz mono WAVs under data/refs/<slug>/. Every
occurrence (kept or dropped) is logged to the ref_clips table with a reason.

Usage (PowerShell, from reveng/spfy4/tools):
    python slice_refs.py --top 5            # first 5 targets by count
    python slice_refs.py --slug <slug>      # one target
    python slice_refs.py --all
    python slice_refs.py --top 3 --qc       # also render QC PNGs

MP3/broadcast EQ is left in (systematic coloring); later passes prefer F0 and
timing metrics over absolute spectrum.
"""
import argparse
import sqlite3
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import numpy as np
import soundfile as sf
from tqdm import tqdm

import config


def ffmpeg_slice(audio_path, start_ms, end_ms, out_path):
    pad = config.SLICE_PAD_MS
    start_s = max(0, start_ms - pad) / 1000.0
    dur_s = max(0.05, (end_ms + pad - (start_ms - pad)) / 1000.0)
    cmd = ["ffmpeg", "-loglevel", "error", "-y",
           "-ss", f"{start_s:.3f}", "-i", audio_path, "-t", f"{dur_s:.3f}",
           "-ac", "1", "-ar", str(config.ANALYSIS_SR),
           "-f", "wav", out_path]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        return r.returncode == 0
    except Exception:
        return False


def energy_trim(x, sr, frame_ms=20, thresh_rel=0.04):
    """Trim leading/trailing silence so members align at speech onset."""
    fl = int(sr * frame_ms / 1000)
    if fl <= 0 or len(x) < fl:
        return x
    n = len(x) // fl
    rms = np.sqrt((x[:n * fl].reshape(n, fl) ** 2).mean(axis=1))
    if rms.max() <= 0:
        return x
    active = np.where(rms > thresh_rel * rms.max())[0]
    if len(active) == 0:
        return x
    a = active[0] * fl
    b = min(len(x), (active[-1] + 1) * fl)
    return x[a:b]


def process_occurrence(member, tmpdir):
    """Slice + trim + measure one occurrence. Returns a candidate dict.
    The decoded array is kept in-memory under 'x' for kept clips only."""
    cue_id, audio_path, start_ms, end_ms, state, basename, srt_index = member
    cand = {"cue_id": cue_id, "audio_path": audio_path, "srt_index": srt_index,
            "state": state, "basename": basename, "kept": 0,
            "reject_reason": "", "dur_ms": None, "rms": None,
            "x": None, "sr": config.ANALYSIS_SR}
    if not audio_path or not Path(audio_path).exists():
        cand["reject_reason"] = "no_audio"
        return cand
    tmp = str(Path(tmpdir) / f"{cue_id}.wav")
    if not ffmpeg_slice(audio_path, start_ms, end_ms, tmp):
        cand["reject_reason"] = "ffmpeg_fail"
        return cand
    try:
        x, sr = sf.read(tmp, dtype="float32")
    except Exception:
        cand["reject_reason"] = "read_fail"
        return cand
    if x.ndim > 1:
        x = x.mean(axis=1)
    x = energy_trim(x, sr)
    cand["sr"] = sr
    cand["dur_ms"] = int(1000 * len(x) / sr) if sr else 0
    cand["rms"] = float(np.sqrt((x ** 2).mean())) if len(x) else 0.0
    cand["x"] = x
    return cand


def select_and_write(slug, cands, keep):
    """Apply duration + RMS QC filters, write kept clips, tag reject reasons."""
    measured = [c for c in cands if c["x"] is not None and c["dur_ms"]]
    if not measured:
        return cands
    med = float(np.median([c["dur_ms"] for c in measured]))
    lo, hi = med * (1 - config.DUR_TOLERANCE), med * (1 + config.DUR_TOLERANCE)
    out_dir = config.REFS_DIR / slug
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.wav"):       # clear stale clips from prior runs
        old.unlink()

    survivors = []
    for c in measured:
        if not (lo <= c["dur_ms"] <= hi):
            c["reject_reason"] = "dur_outlier"
        elif not (config.MIN_KEEP_RMS <= c["rms"] <= config.MAX_KEEP_RMS):
            c["reject_reason"] = "rms_outlier"
        else:
            survivors.append(c)
    survivors.sort(key=lambda c: abs(c["dur_ms"] - med))   # closest to median first

    for c in survivors[:keep]:
        name = f"{c['state']}__{c['basename']}__{c['srt_index']}.wav"
        for bad in ("/", "\\", "／", ":", "*", "?", '"', "<", ">", "|"):
            name = name.replace(bad, "_")
        out = out_dir / name
        sf.write(out, c["x"], c["sr"], subtype="PCM_16")
        c["kept"] = 1
        c["out_path"] = str(out)
    for c in survivors[keep:]:
        c["reject_reason"] = "over_keep_limit"
    return cands


def qc_plot(slug, cands):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    kept = [c for c in cands if c["kept"]][:3]
    if not kept:
        return
    fig, axes = plt.subplots(len(kept), 2, figsize=(14, 3 * len(kept)),
                             squeeze=False)
    for i, c in enumerate(kept):
        x, sr = c["x"], c["sr"]
        axes[i][0].plot(np.arange(len(x)) / sr, x, linewidth=0.3)
        axes[i][0].set_title(f"{c['state']} {c['basename']} "
                             f"#{c['srt_index']} ({c['dur_ms']}ms)")
        axes[i][1].specgram(x, Fs=sr, NFFT=512, noverlap=384, cmap="inferno")
        axes[i][1].set_ylim(0, 4000)
    fig.suptitle(slug)
    fig.tight_layout()
    config.PLOTS_DIR.mkdir(parents=True, exist_ok=True)
    fig.savefig(config.PLOTS_DIR / f"{slug}.png", dpi=90)
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--slug")
    g.add_argument("--top", type=int)
    g.add_argument("--all", action="store_true")
    ap.add_argument("--keep", type=int, default=config.KEEP_PER_CLUSTER)
    ap.add_argument("--max-occ", type=int, default=80,
                    help="max occurrences to slice per target")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--qc", action="store_true", help="render QC PNGs")
    ap.add_argument("--fresh", action="store_true",
                    help="wipe data/refs first (clean full rebuild; avoids "
                         "stale clips when the target set changed)")
    args = ap.parse_args()

    config.ensure_dirs()
    if args.fresh:
        import shutil
        if config.REFS_DIR.exists():
            shutil.rmtree(config.REFS_DIR)
        config.REFS_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(config.DB_PATH)
    cur = con.cursor()

    if args.slug:
        cur.execute("SELECT slug, kind, pattern, count FROM targets WHERE slug=?",
                    (args.slug,))
    else:
        cur.execute("SELECT slug, kind, pattern, count FROM targets "
                    "ORDER BY count DESC")
    targets = cur.fetchall()
    if args.top:
        targets = targets[:args.top]
    if not targets:
        print("No targets. Run phrase_freq.py first.")
        return

    cur.execute("""CREATE TABLE IF NOT EXISTS ref_clips(
        slug TEXT, cue_id INTEGER, audio_path TEXT, srt_index INTEGER,
        state TEXT, basename TEXT, kept INTEGER, reject_reason TEXT,
        dur_ms INTEGER, rms REAL, out_path TEXT)""")
    con.commit()

    for slug, kind, pattern, count in targets:
        cur.execute(
            """SELECT c.id, c.audio_path, c.start_ms, c.end_ms,
                      c.state, c.basename, c.srt_index
               FROM target_members m JOIN cues c ON c.id = m.cue_id
               WHERE m.slug=?""", (slug,))
        members = cur.fetchall()[:args.max_occ]
        print(f"\n[{slug}] kind={kind} count={count} "
              f"slicing {len(members)} occurrences")
        cands = []
        with tempfile.TemporaryDirectory() as tmpdir:
            with ThreadPoolExecutor(max_workers=args.workers) as ex:
                futs = [ex.submit(process_occurrence, m, tmpdir)
                        for m in members]
                for fut in tqdm(as_completed(futs), total=len(futs),
                                desc="slice"):
                    cands.append(fut.result())
            cands = select_and_write(slug, cands, args.keep)
            if args.qc:
                qc_plot(slug, cands)

        cur.execute("DELETE FROM ref_clips WHERE slug=?", (slug,))
        cur.executemany(
            """INSERT INTO ref_clips
               (slug, cue_id, audio_path, srt_index, state, basename,
                kept, reject_reason, dur_ms, rms, out_path)
               VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            [(slug, c["cue_id"], c["audio_path"], c["srt_index"], c["state"],
              c["basename"], c["kept"], c["reject_reason"], c["dur_ms"],
              c["rms"], c.get("out_path")) for c in cands])
        con.commit()
        print(f"    kept {sum(c['kept'] for c in cands)} / {len(cands)}")

    con.close()
    print(f"\nReference clips under {config.REFS_DIR}")


if __name__ == "__main__":
    main()
