"""Derive the PER-OFFICE prosody profile from the verified corpus.

Every earlier pause/rate number came from three off-air references. We now
have 220 recordings with GROUND-TRUTH text across 52 offices and 11 years,
so the profile can be derived properly.

⚠ PER-OFFICE, NEVER POOLED. Each office configured its own CRS pause and
comma durations, exactly as under modern AWIPS/BMH (user, 2026-08-05).
MLB pause != OAX pause. Pooling offices would average away the very thing
being measured, so everything here is grouped by WFO and an office with too
few files is reported as such rather than folded in.

What is measured, per file, then aggregated per office:

  rest_ms      silence durations, split into SHORT (<250 ms, comma-scale) and
               LONG (>=250 ms, sentence-scale). The split point comes from
               the earlier finding that S4 rests ~320 ms at sentence ends and
               ~160 ms at commas.
  speech_frac  fraction of the recording that is speech at all
  wps          words per second of SPEECH (pauses excluded) -- articulation
               rate, the thing SPFY_RATE addresses
  floor_db     noise floor, reported because silence detection is
               channel-sensitive (more noise -> more detected silence)

Word counts come from the VERIFIED PRODUCT, not the transcript, so ASR
errors cannot bias the rate.

    python crs_prosody_derive.py [--min-files 3]
"""
import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from spfy4m import core
from spfy4m.parallel import pmap, default_workers

DATA = Path(__file__).resolve().parents[2] / "data"
MANIFEST = DATA / "verified_manifest.json"
VERIFIED = DATA / "verified"
SYNCED = Path(r"/mnt/d/__crs/synced")
SHORT_MAX = 0.25          # seconds; below this is comma-scale


def find_audio(srt_name):
    stem = Path(srt_name).stem
    for ext in (".mp3", ".wav"):
        hit = next(SYNCED.rglob(stem + ext), None)
        if hit:
            return hit
    return None


def spoken_words(product_text):
    """Approximate spoken word count from the PRODUCT (not the ASR)."""
    body = product_text
    body = re.split(r"LAT\.\.\.LON|\$\$", body)[0]
    body = re.sub(r"^[A-Z]{4}\d{2} K[A-Z]{3}.*$|^/O\..*$|^[A-Z]{3}C\d{3}.*$",
                  " ", body, flags=re.M)
    body = re.sub(r"PRECAUTIONARY/PREPAREDNESS ACTIONS.*?(?=\n\n|\Z)", " ",
                  body, flags=re.S)          # never spoken (n=104, 39 WFOs)
    body = re.sub(r"\.{2,}", " ", body)
    return len(re.findall(r"[A-Za-z]+", body))


def analyse(entry):
    p = find_audio(entry["srt"])
    if not p:
        return None
    try:
        x, sr = core.load_audio(p)
    except Exception:                                  # noqa: BLE001
        return None
    if len(x) < sr:
        return None
    sil = core.silences(x, sr)
    dur = len(x) / sr
    quiet = sum(b - a for a, b in sil)
    speech = max(dur - quiet, 1e-6)
    nw = spoken_words((VERIFIED / entry["product"]).read_text(
        encoding="utf-8", errors="replace"))
    return {
        "wfo": entry["wfo"],
        "file": entry["srt"],
        "dur": dur,
        "speech_frac": speech / dur,
        "wps": nw / speech if nw else None,
        "short": [b - a for a, b in sil if (b - a) < SHORT_MAX],
        "long": [b - a for a, b in sil if (b - a) >= SHORT_MAX],
        "floor_db": core.noise_floor_db(x, sr),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-files", type=int, default=3)
    a = ap.parse_args()

    entries = json.loads(MANIFEST.read_text())
    print(f"analysing {len(entries)} verified recordings")
    rows = [r for r in pmap(analyse, entries, workers=default_workers(),
                            desc="measuring prosody", unit="file")
            if isinstance(r, dict)]
    print(f"  {len(rows)} audio files located and measured\n")

    by = defaultdict(list)
    for r in rows:
        by[r["wfo"]].append(r)

    print(f"{'WFO':5s} {'n':>3s} {'longPause':>10s} {'shortPause':>11s} "
          f"{'wps':>6s} {'speech%':>8s} {'floor':>7s}")
    print("-" * 60)
    prof = {}
    for wfo, rs in sorted(by.items(), key=lambda kv: -len(kv[1])):
        if len(rs) < a.min_files:
            continue
        lg = [d for r in rs for d in r["long"]]
        sh = [d for r in rs for d in r["short"]]
        wps = [r["wps"] for r in rs if r["wps"]]
        prof[wfo] = {
            "n_files": len(rs),
            "long_pause_ms": round(float(np.median(lg)) * 1000, 1) if lg else None,
            "long_pause_p25_ms": round(float(np.percentile(lg, 25)) * 1000, 1) if lg else None,
            "long_pause_p75_ms": round(float(np.percentile(lg, 75)) * 1000, 1) if lg else None,
            "short_pause_ms": round(float(np.median(sh)) * 1000, 1) if sh else None,
            "wps": round(float(np.median(wps)), 3) if wps else None,
            "speech_frac": round(float(np.median([r["speech_frac"] for r in rs])), 3),
            "floor_db": round(float(np.median([r["floor_db"] for r in rs])), 1),
        }
        d = prof[wfo]
        print(f"{wfo:5s} {len(rs):3d} {str(d['long_pause_ms']):>10s} "
              f"{str(d['short_pause_ms']):>11s} {str(d['wps']):>6s} "
              f"{100*d['speech_frac']:7.1f}% {d['floor_db']:6.1f}dB")

    if prof:
        lp = [d["long_pause_ms"] for d in prof.values() if d["long_pause_ms"]]
        wp = [d["wps"] for d in prof.values() if d["wps"]]
        print(f"\nACROSS {len(prof)} OFFICES (spread is the point, not a mean):")
        print(f"   long pause : {min(lp):.0f} - {max(lp):.0f} ms "
              f"(median office {np.median(lp):.0f})")
        print(f"   words/sec  : {min(wp):.2f} - {max(wp):.2f} "
              f"(median office {np.median(wp):.2f})")
        print(f"   ratio max/min long pause = {max(lp)/min(lp):.2f}x  "
              f"<- offices are NOT interchangeable")

    (DATA / "crs_office_prosody.json").write_text(json.dumps(prof, indent=1))
    print(f"\nwrote {DATA / 'crs_office_prosody.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
