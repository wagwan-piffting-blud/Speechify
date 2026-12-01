#!/usr/bin/env python3
"""Cut a StyleTTS2 training corpus out of an ALIGNED CRS corpus.

Reproduces the layout Donna's ST2 run used, from the same kind of inputs:

    <out>/wavs/<stem>_<nnn>.wav    24 kHz mono, 2-5 s per segment
    <out>/segments.json            [{stem, lo, hi, text}] -- provenance
    <out>/text_list.txt            <wav>|<text>|<speaker_id>

⭐ THE TEXT IS THE WORD TIER, which is the FE spelling the engine actually
spoke -- Donna's lists read "temperature fifty wun dew point thirty four", not
"51". Phonemising the digits instead would label the audio with words it does
not contain ([[feedback_txt_is_ground_truth_not_fe]]).

⭐ SEGMENTS ARE CUT AT SILENCE, never mid-word. `project_st2_slm_needs_5s_segments`
is the upper bound and Donna's ran 2.0-4.2 s at a 2.4 s median, so the target
band here is the same. A segment that starts or ends inside a word teaches the
model a truncated phone.

⚠ AUDIO COMES FROM THE SOURCE MP3, not the 8 kHz build wav. The VDB is 8 kHz
because the container is; the mp3s are 16 kHz and carry real energy to ~6.3 kHz
([[project_crs_is_not_8khz]], [[project_donna_mp3s_hold_2k_more_bandwidth]]).
Resampled up to 24 kHz because that is the rate ST2's config expects -- that
adds no information, it just matches the model.

⚠ Phonemisation is NOT done here. ST2's front end is espeak
([[project_st2_frontend_is_espeak]]) and espeak-ng installs cleanly on Linux;
run `vb_st2phones.py` on the training host to turn text_list.txt into
train_list.txt / val_list.txt.

    py vb_st2corpus.py --tg-dir /home/wags/ctmp/crstom_tg8_flat_ob \\
        --mp3-dir /mnt/d/__crs/wayback_by_speaker/tom \\
        --out /home/wags/ctmp/st2_tom
"""
import argparse
import json
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

TIER = re.compile(r'name = "(\w+)"')
IV = re.compile(r"intervals \[\d+\]:\s*xmin = ([\d.]+)\s*xmax = ([\d.]+)\s*"
                r'text = "([^"]*)"')


def word_tier(p):
    """[(lo, hi, word)] from the `words` tier; "" marks silence."""
    t = p.read_text(encoding="utf-8", errors="replace")
    names = [(m.start(), m.group(1)) for m in TIER.finditer(t)]
    if not names:
        return []
    start = next((s for s, n in names if n == "words"), None)
    if start is None:
        return []
    end = next((s for s, _n in names if s > start), len(t))
    return [(float(a), float(b), c.strip())
            for a, b, c in IV.findall(t[start:end])]


def segments(words, min_s, max_s, pad):
    """Greedy runs of words between silences, capped at max_s.

    A silence interval ends the current run. Runs longer than max_s are split
    at the widest internal word gap, never inside a word.
    """
    out, cur = [], []
    for lo, hi, w in words:
        if not w:
            if cur:
                out.append(cur)
                cur = []
            continue
        cur.append((lo, hi, w))
    if cur:
        out.append(cur)

    final = []
    stack = [r for r in out if r]
    while stack:
        r = stack.pop(0)
        lo, hi = r[0][0], r[-1][1]
        if hi - lo <= max_s or len(r) < 4:
            if hi - lo >= min_s:
                final.append(r)
            continue
        gaps = [(r[i + 1][0] - r[i][1], i) for i in range(len(r) - 1)]
        _g, i = max(gaps)
        stack.insert(0, r[:i + 1])
        stack.insert(1, r[i + 1:])
    final.sort(key=lambda r: r[0][0])
    return [(max(0.0, r[0][0] - pad), r[-1][1] + pad,
             " ".join(w for _a, _b, w in r)) for r in final]


def cut(job):
    src, dst, lo, hi, rate = job
    r = subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
         "-ss", f"{lo:.3f}", "-t", f"{hi - lo:.3f}", "-i", str(src),
         "-ac", "1", "-ar", str(rate), "-sample_fmt", "s16", str(dst)],
        capture_output=True, text=True)
    return dst.name if r.returncode == 0 and dst.is_file() else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tg-dir", required=True)
    ap.add_argument("--mp3-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--rate", type=int, default=24000)
    ap.add_argument("--min-sec", type=float, default=2.0)
    ap.add_argument("--max-sec", type=float, default=5.0)
    ap.add_argument("--pad", type=float, default=0.05)
    ap.add_argument("--min-words", type=int, default=3)
    ap.add_argument("--speaker", default="0")
    ap.add_argument("--workers", type=int, default=min(24, os.cpu_count() or 4))
    a = ap.parse_args()

    out = Path(a.out)
    (out / "wavs").mkdir(parents=True, exist_ok=True)
    tgs = sorted(Path(a.tg_dir).glob("*.TextGrid"))
    print(f"{len(tgs):,} TextGrids -> {out}")

    jobs, meta, no_mp3, short = [], [], 0, 0
    for tg in tgs:
        mp3 = Path(a.mp3_dir) / f"{tg.stem}.mp3"
        if not mp3.is_file():
            no_mp3 += 1
            continue
        for i, (lo, hi, text) in enumerate(
                segments(word_tier(tg), a.min_sec, a.max_sec, a.pad)):
            if len(text.split()) < a.min_words:
                short += 1
                continue
            name = f"{tg.stem}_{i:03d}.wav"
            jobs.append((mp3, out / "wavs" / name, lo, hi, a.rate))
            meta.append({"wav": name, "stem": tg.stem,
                         "lo": round(lo, 3), "hi": round(hi, 3),
                         "text": text})
    print(f"  {len(jobs):,} segments   ({no_mp3} without an mp3, "
          f"{short} under {a.min_words} words)")
    if not jobs:
        return 1

    ok = 0
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        for r in ex.map(cut, jobs):
            ok += r is not None
    print(f"  {ok:,} cut at {a.rate} Hz")

    keep = {j[1].name for j in jobs}
    meta = [m for m in meta if m["wav"] in keep]
    (out / "segments.json").write_text(json.dumps(meta), encoding="utf-8")
    with open(out / "text_list.txt", "w", encoding="utf-8") as f:
        for m in meta:
            f.write(f"{m['wav']}|{m['text']}|{a.speaker}\n")
    secs = sum(m["hi"] - m["lo"] for m in meta)
    print(f"  {secs / 3600.0:.2f} h over {len(meta):,} segments, "
          f"mean {secs / max(len(meta), 1):.1f}s")
    print(f"  wrote segments.json and text_list.txt")
    return 0


if __name__ == "__main__":
    sys.exit(main())
