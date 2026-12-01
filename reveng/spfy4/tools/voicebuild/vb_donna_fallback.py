#!/usr/bin/env python3
"""Re-route recordings the aligner rejected, so none are lost.

With the .lab files corrected the audit sits at 0.950 against a 0.960 ceiling,
but 53 recordings still produce no TextGrid at all -- 46 of them product-route.
OOV is now zero, so the cause is no longer vocabulary: it is text that does not
match its audio. The section matcher picks the best-scoring section, and its
median match to what she says is 0.760, so a share of its picks are simply the
wrong section, and MFA refuses rather than aligning nonsense.

MFA refusing is a USEFUL SIGNAL, not an obstacle: it is the aligner reporting
that the words and the audio disagree. So those recordings fall back to the
transcript, which matches its audio by construction. That is what the routing
manifest is for -- a recording changes source, never disappears.

    python vb_donna_fallback.py
"""
import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import DATA, REPO  # noqa: E402
import vb_fe  # noqa: E402
import vb_sectmatch as SM  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", default="donnart")
    a = ap.parse_args()

    root = REPO / "reveng" / "en-US" / a.voice / "output"
    wdir, gdir = root / "audio", root / "audio_tg"
    man = json.loads(
        (DATA / "vb_donna_manifest.json").read_text(encoding="utf-8"))
    routes = {r["file"].rsplit(".", 1)[0]: r for r in json.loads(
        (DATA / "vb_donna_routes.json").read_text(encoding="utf-8"))}

    stuck = [m for m in man
             if (wdir / f"{m['stem']}.fe").is_file()
             and not (gdir / f"{m['stem']}.TextGrid").is_file()]
    print(f"{len(stuck)} recordings without a TextGrid")
    was = Counter(m["route"] for m in stuck)
    print("  previous route: " + ", ".join(f"{k}={v}" for k, v in
                                           was.most_common()))

    texts, keep = {}, []
    for m in stuck:
        s = m["stem"]
        r = routes.get(s)
        if not r:
            continue
        heard = SM.whisper_text(r["office"], r["timestamp"], r["stem"])
        if heard and heard.strip():
            texts[s] = heard.strip()
            keep.append(s)
    print(f"  {len(keep)} have a transcript to fall back to")
    if not keep:
        return 0

    vcf = str(REPO / "en-US" / "jill" / "jill.vcf")
    bodies = vb_fe.host_bodies([texts[s] for s in keep], vcf)
    n = 0
    for s, body in zip(keep, bodies):
        if not body:
            continue
        (wdir / f"{s}.fe").write_text(body.strip(), encoding="utf-8")
        (wdir / f"{s}.txt").write_text(texts[s], encoding="utf-8")
        (wdir / f"{s}.lab").write_text(" ".join(vb_fe.parse_words(body)),
                                       encoding="utf-8")
        n += 1
    print(f"  rewrote {n} to the ASR transcript")

    for m in man:
        if m["stem"] in texts:
            m["route"] = "asr_fallback"
    (DATA / "vb_donna_manifest.json").write_text(json.dumps(man, indent=1),
                                                 encoding="utf-8")
    print(f"  manifest updated; re-run the dictionary and MFA to pick them up")
    return 0


if __name__ == "__main__":
    sys.exit(main())
