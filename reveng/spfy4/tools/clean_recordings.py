#!/usr/bin/env python3
"""
Rank whole CORPUS RECORDINGS (not short slices) by cleanliness, so the user can
listen and ground-truth (a) whether the ranking is right and (b) whether the
cleanest clips are even Speechify 4. Candidates = files with [Tom] era
(2008-2016) cues. For each, ffmpeg-extracts a chunk and scores SNR + noise floor.

    /home/wags/.venvs/speechify/bin/python clean_recordings.py --top 10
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

NF = 512
CHUNK_S = 30
MIN_DUR_S = 18          # need enough speech to judge prosody by ear


def score_file(path, dur_ms):
    """Extract a mid-file chunk and return (snr_db, noise_floor_db) or None."""
    start = max(0.0, (dur_ms / 1000.0) * 0.30) if dur_ms else 5.0
    with tempfile.TemporaryDirectory() as td:
        out = str(Path(td) / "c.wav")
        try:
            r = subprocess.run(
                ["ffmpeg", "-loglevel", "error", "-y", "-ss", f"{start:.2f}",
                 "-i", path, "-t", str(CHUNK_S), "-ac", "1", "-ar",
                 str(config.ANALYSIS_SR), out],
                capture_output=True, text=True, timeout=60)
            if r.returncode != 0:
                return None
            x, sr = sf.read(out, dtype="float64")
        except Exception:
            return None
    if x.ndim > 1:
        x = x.mean(axis=1)
    if len(x) < NF * 20:
        return None
    win = np.hanning(NF)
    hop = NF // 2
    n = 1 + (len(x) - NF) // hop
    e = np.array([(np.abs(np.fft.rfft(x[i * hop:i * hop + NF] * win)) ** 2).sum()
                  for i in range(n)])
    if len(e) < 10:
        return None
    sp = e[e >= np.percentile(e, 70)].mean()
    si = e[e <= np.percentile(e, 20)].mean()
    snr = 10 * np.log10(sp / (si + 1e-12))
    noise = 10 * np.log10(si / (e.max() + 1e-12))     # noise floor re peak
    return float(snr), float(noise)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", type=int, default=10)
    ap.add_argument("--workers", type=int, default=10)
    ap.add_argument("--limit", type=int, default=0, help="debug: sample N files")
    args = ap.parse_args()

    con = sqlite3.connect(config.DB_PATH)
    rows = con.execute(
        "SELECT c.audio_path, c.state, MIN(c.year), COUNT(*), af.probed_dur_ms "
        "FROM cues c JOIN audio_files af ON af.audio_path=c.audio_path "
        "WHERE c.speaker='Tom' AND c.year BETWEEN 2008 AND 2016 "
        "AND c.audio_path IS NOT NULL AND af.present=1 "
        "GROUP BY c.audio_path HAVING COUNT(*)>=3").fetchall()
    con.close()
    rows = [r for r in rows if (r[4] or 0) >= MIN_DUR_S * 1000]
    if args.limit:
        rows = rows[:args.limit]
    print(f"Scoring {len(rows)} [Tom] 2008-2016 recordings (>= {MIN_DUR_S}s)...")

    scored = []
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {ex.submit(score_file, r[0], r[4]): r for r in rows}
        for fut in tqdm(as_completed(futs), total=len(futs), desc="score"):
            r = futs[fut]
            s = fut.result()
            if s:
                scored.append((s[0], s[1], r[0], r[1], r[2], r[4]))

    scored.sort(reverse=True)            # by SNR
    print(f"\n=== TOP {args.top} CLEANEST [Tom] RECORDINGS ===")
    print(f"{'#':>2} {'SNR':>5} {'nfloor':>6} {'year':>4} {'dur':>5}  state / file")
    out_lines = []
    for i, (snr, nfl, path, state, year, dur) in enumerate(scored[:args.top], 1):
        name = Path(path).name
        line = (f"{i:>2} {snr:5.1f} {nfl:6.1f} {year:>4} {int((dur or 0)/1000):>4}s  "
                f"{state} / {name}")
        print(line)
        out_lines.append(f"{i}\t{snr:.1f}\t{path}")
    listing = config.DATA_DIR / "cleanest_recordings.txt"
    listing.write_text("\n".join(out_lines), encoding="utf-8")
    print(f"\nFull paths -> {listing}")
    print("(open these directly from /mnt/d/__crs/synced/... and listen)")


if __name__ == "__main__":
    main()
