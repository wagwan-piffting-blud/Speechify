#!/usr/bin/env python3
"""Assemble the Donna build corpus: audio, text, FE phone truth, MFA inputs.

Consumes the routing manifest (`vb_datecheck.py --write`) so EVERY recording we
hold is included, each with the best text its route can give:

    product        the archived section, prose-normalised
    cli_template   narrative rebuilt from the climate table (verified figures)
    asr            the transcript -- the only thing that can exist for the 211
                   whose products were never transmitted

Per recording it writes:

    <stem>.wav   8 kHz mono 16-bit, the rate the VDB stores
    <stem>.txt   the chosen text, with its route recorded in the manifest
    <stem>.lab   the same text, for the aligner
    <stem>.fe    the FRONT END's own phone stream for that text

⚠ The `.fe` is the phone truth and it comes from the front end, never from the
aligner: MFA supplies TIMING only. That separation is what `vb_build1` needs,
and getting it wrong -- labels from a truncated transcript -- is what destroyed
the previous build.

⚠ Nothing is excluded. A recording with weak text still yields units; dropping
it would lose audio that cannot be re-recorded.

    python vb_donna_assemble.py --limit 20     # prove the rate first
    python vb_donna_assemble.py
"""
import argparse
import json
import os
import re
import sqlite3
import subprocess
import sys
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import BY_SPEAKER, DATA, REPO  # noqa: E402
import vb_fe  # noqa: E402
import vb_sectmatch as SM  # noqa: E402
import vb_cli  # noqa: E402
from vb_prose import to_prose  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

_TAGGED = re.compile(r"tagged output \(\d+ bytes\):(.*)$", re.S)


def decode(job):
    src, dst = job
    if dst.is_file():
        try:
            with wave.open(str(dst)) as w:
                if w.getnframes() > 0:
                    return dst.stem, w.getnframes() / float(w.getframerate())
        except (OSError, wave.Error):
            pass
    p = subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(src),
         "-ac", "1", "-ar", "8000", "-sample_fmt", "s16", str(dst)],
        capture_output=True, text=True)
    if p.returncode != 0 or not dst.is_file():
        return dst.stem, 0.0
    with wave.open(str(dst)) as w:
        return dst.stem, w.getnframes() / float(w.getframerate())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", default="donnart")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=min(24, os.cpu_count() or 4))
    a = ap.parse_args()

    routes = json.loads(
        (DATA / "vb_donna_routes.json").read_text(encoding="utf-8"))
    if a.limit:
        routes = routes[:a.limit]
    out = REPO / "reveng" / "en-US" / a.voice / "output" / "audio"
    out.mkdir(parents=True, exist_ok=True)
    print(f"{len(routes)} recordings -> {out}")

    con = sqlite3.connect(f"file:{DATA/'wayback.sqlite'}?mode=ro", uri=True)
    pid_of = {}
    for office, stem, timestamp, pid in con.execute(
            "SELECT office, stem, timestamp, product_id FROM texts"):
        if pid:
            pid_of[((office or "").lower(), str(timestamp), stem)] = pid
    con.close()
    iem = SM.iem_index()

    # ---- text, per route -------------------------------------------------
    texts, used = {}, {}
    for r in routes:
        key = (r["office"], r["timestamp"], r["stem"])
        stem = Path(r["file"]).stem
        heard = SM.whisper_text(*key)
        body = iem.get(r["product_id"]) if r["product_id"] else None
        text, route = None, r["route"]
        if route == "cli_template" and body:
            text = vb_cli.narrate(vb_cli.parse_cli(body))
        elif route == "product" and body and heard:
            pick = SM.choose(heard, SM.candidates(body, "section"), None,
                             "order")
            if pick:
                text = to_prose(pick[1], True, True)
        if not text or not text.strip():
            # Fall back rather than drop. Weak text still yields units.
            text, route = (heard or ""), "asr"
        if not text.strip():
            route = "none"
        texts[stem] = text.strip()
        used[stem] = route

    n_by = {}
    for v in used.values():
        n_by[v] = n_by.get(v, 0) + 1
    print("  text source actually used: " + ", ".join(
        f"{k}={v}" for k, v in sorted(n_by.items())))

    # ---- audio -----------------------------------------------------------
    jobs = [(Path(BY_SPEAKER) / "donna" / r["file"],
             out / (Path(r["file"]).stem + ".wav")) for r in routes]
    import time
    t0 = time.time()
    secs = 0.0
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        for i, (stem, dur) in enumerate(ex.map(decode, jobs), 1):
            secs += dur
            if i % max(1, len(jobs) // 6) == 0:
                print(f"    decoded {i}/{len(jobs)}  {time.time()-t0:.1f}s")
    print(f"  {secs/3600.0:.2f} hours of audio ({secs/60.0:,.1f} min)")

    # ---- FE phone truth --------------------------------------------------
    stems = [Path(r["file"]).stem for r in routes]
    keep = [s for s in stems if texts.get(s)]
    vcf = str(REPO / "en-US" / "jill" / "jill.vcf")
    print(f"  front end over {len(keep)} texts ...")
    bodies = vb_fe.host_bodies([texts[s] for s in keep], vcf)
    n_fe = 0
    for s, body in zip(keep, bodies):
        if not body:
            continue
        (out / f"{s}.fe").write_text(body.strip(), encoding="utf-8")
        (out / f"{s}.txt").write_text(texts[s], encoding="utf-8")
        # ⚠ THE .lab IS THE FRONT END'S REALIZED WORDS, NEVER THE INPUT TEXT.
        # The FE rewrites before it speaks -- `51` is "fifty one", `mph` is
        # spoken E-M-P-H -- and the dictionary is built from ITS pronunciations,
        # so it is keyed on those words. Handing the aligner the raw text told
        # it the audio contains "10" and "15", which are not in the dictionary
        # at all: 24% of tokens OOV overall and 35% on the number-dense product
        # route, which is why 46 of its 63 files would not align. This is what
        # `vb_relabel.py` exists to do; skipping it cost a full alignment pass.
        (out / f"{s}.lab").write_text(" ".join(vb_fe.parse_words(body)),
                                      encoding="utf-8")
        n_fe += 1
    print(f"  wrote {n_fe} .fe/.txt/.lab")

    manifest = [{"stem": s, "route": used[s], "chars": len(texts.get(s, "")),
                 "has_fe": (out / f"{s}.fe").is_file(),
                 "has_wav": (out / f"{s}.wav").is_file()} for s in stems]
    mp = DATA / "vb_donna_manifest.json"
    mp.write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    ready = sum(1 for m in manifest if m["has_fe"] and m["has_wav"])
    print(f"\n  {ready}/{len(manifest)} recordings have BOTH audio and phone "
          f"truth")
    print(f"  wrote {mp}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
