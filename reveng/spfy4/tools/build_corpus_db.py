#!/usr/bin/env python3
"""
Step 1 — Corpus index.

Parse every SubRip (.srt) under SRT_ROOT into a SQLite database (corpus.db),
one row per cue, plus an audio_files table that ffprobes each source recording
to CONFIRM the assumed 10 kHz / mono format rather than trust it.

Usage (PowerShell, from reveng/spfy4/tools):
    python build_corpus_db.py                 # parse + ffprobe (default)
    python build_corpus_db.py --no-probe      # skip ffprobe (fast)
    python build_corpus_db.py --workers 16
    python build_corpus_db.py --limit 50      # debug: first 50 srt files

Re-running rebuilds cues/audio_files from scratch (idempotent).
"""
import argparse
import json
import re
import sqlite3
import subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed

from tqdm import tqdm

import config

# HH:MM:SS,mmm --> HH:MM:SS,mmm  (tolerate '.' separator and 1-3 digit ms)
TS_RE = re.compile(
    r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*"
    r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})"
)
SPEAKER_RE = re.compile(r"^\s*\[([^\]]+)\]\s*")


def ts_to_ms(h, m, s, ms):
    return ((int(h) * 60 + int(m)) * 60 + int(s)) * 1000 + int(ms)


def parse_srt(path):
    """Return a list of cue dicts for one .srt file. Tolerant of missing
    index lines, ',' or '.' ms separators, and multi-line cue text."""
    try:
        raw = path.read_text(encoding="utf-8-sig", errors="replace")
    except Exception:
        return []
    state = path.parent.name
    basename = path.stem
    year = config.year_of(basename)
    audio_path, audio_ext = config.resolve_audio(state, basename)
    audio_str = str(audio_path) if audio_path else None
    cues = []
    for block in re.split(r"\r?\n\r?\n+", raw):
        lines = [ln for ln in block.splitlines() if ln.strip() != ""]
        if not lines:
            continue
        # Locate the timestamp line inside the block.
        ts_idx, ts_match = None, None
        for i, ln in enumerate(lines):
            m = TS_RE.search(ln)
            if m:
                ts_idx, ts_match = i, m
                break
        if ts_idx is None:
            continue
        srt_index = None
        if ts_idx >= 1 and lines[ts_idx - 1].strip().isdigit():
            srt_index = int(lines[ts_idx - 1].strip())
        g = ts_match.groups()
        start_ms = ts_to_ms(g[0], g[1], g[2], g[3])
        end_ms = ts_to_ms(g[4], g[5], g[6], g[7])
        text = " ".join(lines[ts_idx + 1:]).strip()
        speaker = None
        sm = SPEAKER_RE.match(text)
        if sm:
            speaker = sm.group(1).strip()
            text = text[sm.end():].strip()
        cues.append({
            "state": state, "basename": basename, "year": year,
            "audio_path": audio_str, "audio_ext": audio_ext,
            "srt_index": srt_index, "speaker": speaker, "text": text,
            "start_ms": start_ms, "end_ms": end_ms,
            "dur_ms": max(0, end_ms - start_ms),
        })
    return cues


def ffprobe_audio(audio_path):
    """Return (sample_rate, duration_ms) or (None, None)."""
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "a:0",
             "-show_entries", "stream=sample_rate",
             "-show_entries", "format=duration",
             "-of", "json", audio_path],
            capture_output=True, text=True, timeout=60,
        )
        info = json.loads(out.stdout or "{}")
        streams = info.get("streams") or []
        sr = int(streams[0].get("sample_rate") or 0) or None if streams else None
        dur = info.get("format", {}).get("duration")
        dur_ms = int(float(dur) * 1000) if dur else None
        return sr, dur_ms
    except Exception:
        return None, None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-probe", action="store_true",
                    help="skip ffprobe of source audio (fast)")
    ap.add_argument("--workers", type=int, default=12)
    ap.add_argument("--limit", type=int, default=0,
                    help="debug: only parse the first N srt files")
    args = ap.parse_args()

    config.ensure_dirs()

    srt_files = sorted(config.SRT_ROOT.rglob("*.srt"))
    if args.limit:
        srt_files = srt_files[:args.limit]
    print(f"Found {len(srt_files)} .srt files under {config.SRT_ROOT}")

    all_cues = []
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = [ex.submit(parse_srt, p) for p in srt_files]
        for fut in tqdm(as_completed(futs), total=len(futs), desc="parse srt"):
            all_cues.extend(fut.result())
    print(f"Parsed {len(all_cues)} cues")

    # --- Build DB -----------------------------------------------------------
    if config.DB_PATH.exists():
        config.DB_PATH.unlink()
    con = sqlite3.connect(config.DB_PATH)
    cur = con.cursor()
    cur.executescript("""
        CREATE TABLE cues(
            id        INTEGER PRIMARY KEY,
            state     TEXT,
            basename  TEXT,
            year      INTEGER,
            audio_path TEXT,
            audio_ext TEXT,
            srt_index INTEGER,
            speaker   TEXT,
            text      TEXT,
            start_ms  INTEGER,
            end_ms    INTEGER,
            dur_ms    INTEGER
        );
        CREATE TABLE audio_files(
            audio_path    TEXT PRIMARY KEY,
            state         TEXT,
            basename      TEXT,
            year          INTEGER,
            present       INTEGER,
            probed_sr     INTEGER,
            probed_dur_ms INTEGER
        );
    """)
    cur.executemany(
        """INSERT INTO cues(state, basename, year, audio_path, audio_ext,
                            srt_index, speaker, text, start_ms, end_ms, dur_ms)
           VALUES(:state,:basename,:year,:audio_path,:audio_ext,:srt_index,
                  :speaker,:text,:start_ms,:end_ms,:dur_ms)""",
        all_cues,
    )
    con.commit()

    # --- audio_files: distinct resolved audio paths -------------------------
    audio_rows = {}
    for c in all_cues:
        ap = c["audio_path"]
        if ap and ap not in audio_rows:
            audio_rows[ap] = (c["state"], c["basename"])
    print(f"{len(audio_rows)} distinct source audio files referenced")

    probed = {}
    if not args.no_probe and audio_rows:
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            futs = {ex.submit(ffprobe_audio, ap): ap for ap in audio_rows}
            for fut in tqdm(as_completed(futs), total=len(futs),
                            desc="ffprobe"):
                probed[futs[fut]] = fut.result()

    for ap, (state, basename) in audio_rows.items():
        sr, dur_ms = probed.get(ap, (None, None))
        cur.execute(
            """INSERT OR REPLACE INTO audio_files
               (audio_path, state, basename, year, present, probed_sr, probed_dur_ms)
               VALUES(?,?,?,?,?,?,?)""",
            (ap, state, basename, config.year_of(basename), 1, sr, dur_ms))
    con.commit()

    cur.executescript("""
        CREATE INDEX idx_cues_speaker ON cues(speaker);
        CREATE INDEX idx_cues_state   ON cues(state);
        CREATE INDEX idx_cues_audio   ON cues(audio_path);
        CREATE INDEX idx_cues_year    ON cues(year);
    """)
    con.commit()

    # --- Summary ------------------------------------------------------------
    def scalar(q, *a):
        cur.execute(q, a)
        return cur.fetchone()[0]

    print("\n=== SUMMARY ===")
    print(f"cues total      : {scalar('SELECT COUNT(*) FROM cues')}")
    print(f"cues [Tom]      : "
          f"{scalar('SELECT COUNT(*) FROM cues WHERE speaker=?', config.TARGET_SPEAKER)}")
    print(f"cues w/o audio  : {scalar('SELECT COUNT(*) FROM cues WHERE audio_path IS NULL')}")
    print(f"[Tom] in era {config.ERA_MIN_YEAR}-{config.ERA_MAX_YEAR}: "
          f"{scalar('SELECT COUNT(*) FROM cues WHERE speaker=? AND year BETWEEN ? AND ?', config.TARGET_SPEAKER, config.ERA_MIN_YEAR, config.ERA_MAX_YEAR)}")
    cur.execute("SELECT speaker, COUNT(*) FROM cues GROUP BY speaker "
                "ORDER BY COUNT(*) DESC LIMIT 15")
    print("speakers        :")
    for spk, n in cur.fetchall():
        print(f"    {spk!r:22} {n}")
    if not args.no_probe:
        cur.execute("SELECT probed_sr, COUNT(*) FROM audio_files "
                    "GROUP BY probed_sr ORDER BY COUNT(*) DESC")
        print("source sample rates:")
        for sr, n in cur.fetchall():
            print(f"    {sr} Hz : {n}")
    con.close()
    print(f"\nWrote {config.DB_PATH}")


if __name__ == "__main__":
    main()
