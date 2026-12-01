#!/usr/bin/env python3
"""ASR accuracy on PROSE -- the domain Donna is actually in -- and whether
domain conditioning improves it.

The 9.2% figure measured earlier is withdrawn: it came from renders of RAW
product markup, where the engine speaks "dot Wednesday night" and spells
acronyms letter by letter ("tea doubleyou cea", "keigh tea"). Donna says none
of that -- 0 markers in 21,923 words. Measuring on the wrong text layer gives
a number that describes nothing.

So: prose-normalise corpus text, render it, and score ASR against the front
end's OWN phone stream for those renders. Same engine, same 8 kHz, same voice,
now the same text layer.

Then the second question, on the same material: does priming Whisper with
CRS phrasing help? The domain is formulaic and the vocabulary is closed, which
is exactly when an initial_prompt should pay -- and exactly when it can also
cause the model to hallucinate the prompt back, so it is measured, not assumed.

    python vb_proseceiling.py --n 60 --render
    python vb_proseceiling.py --n 60           # reuse existing prose renders
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import BUILD, DATA, REPO  # noqa: E402
import vb_fe  # noqa: E402
from vb_prose import to_prose  # noqa: E402
from vb_asrper import edit_rate  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

SYNTH = BUILD / "src" / "cli" / "spfy_synth.exe"
OUT = REPO / "reveng" / "en-US" / "jillrt" / "output" / "prose"
_TAGGED = re.compile(r"tagged output \(\d+ bytes\):(.*)$", re.S)

# Real CRS phrasing, prose form with acronyms expanded -- what the box says,
# not what the bulletin looks like.
PROMPT = ("National Weather Service forecast. Today, mostly sunny with a "
          "chance of showers and thunderstorms in the afternoon. North winds "
          "10 to 20 miles per hour becoming southwest. Waves 2 to 4 feet. "
          "Lows in the mid 40s, highs near 70. A small craft advisory is in "
          "effect until 9 P M Eastern Daylight Time. Visibility one nautical "
          "mile or less in fog.")


def render(job):
    text, stem = job
    vd = REPO / "en-US" / "jill"
    wav = OUT / f"{stem}.wav"
    p = subprocess.run(
        [str(SYNTH), str(vd / "jill.vin"), str(vd / "jill8.vdb"),
         str(vd / "jill.vcf"), text, str(wav)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=300)
    if p.returncode != 0 or not wav.is_file():
        return stem, False
    m = _TAGGED.search((p.stderr or "") + "\n" + (p.stdout or ""))
    if not m:
        return stem, False
    (OUT / f"{stem}.fe").write_text(m.group(1).strip(), encoding="utf-8")
    (OUT / f"{stem}.txt").write_text(text, encoding="utf-8")
    return stem, True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=60)
    ap.add_argument("--model", default="large-v3")
    ap.add_argument("--render", action="store_true")
    ap.add_argument("--workers", type=int, default=min(20, os.cpu_count() or 4))
    a = ap.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    rows = json.loads(
        (DATA / "vb_corpus.json").read_text(encoding="utf-8"))["rows"]
    src = [r for r in rows if r["source"] == "existing"
           and 8 <= len(r["text"].split()) <= 40]
    rnd = __import__("random").Random(9)
    src = rnd.sample(src, min(a.n, len(src)))

    if a.render:
        jobs = []
        for r in src:
            prose = to_prose(r["text"], True, True)
            if prose.strip():
                jobs.append((prose, r["id"]))
        print(f"rendering {len(jobs)} prose lines -> {OUT}")
        with ThreadPoolExecutor(max_workers=a.workers) as ex:
            res = list(ex.map(render, jobs))
        ok = sum(1 for _s, o in res if o)
        print(f"  {ok}/{len(jobs)} rendered")

    stems = [r["id"] for r in src
             if (OUT / f"{r['id']}.wav").is_file()
             and (OUT / f"{r['id']}.fe").is_file()]
    if not stems:
        print("no prose renders; run with --render", file=sys.stderr)
        return 1
    print(f"{len(stems)} prose renders to score")

    refs = {}
    for s in stems:
        refs[s] = [p for p in vb_fe.parse_block(
            (OUT / f"{s}.fe").read_text(encoding="utf-8", errors="replace"),
            keep_pau=True) if p is not vb_fe.BREAK]

    from faster_whisper import WhisperModel
    m = WhisperModel(a.model, device="cpu", compute_type="int8",
                     cpu_threads=min(16, os.cpu_count() or 4))
    print(f"{a.model} on cpu\n")

    vcf = str(REPO / "en-US" / "jill" / "jill.vcf")

    def run(prompt):
        texts = []
        for s in stems:
            segs, _ = m.transcribe(str(OUT / f"{s}.wav"), language="en",
                                   beam_size=5, initial_prompt=prompt)
            texts.append(" ".join(x.text for x in segs))
        bodies = vb_fe.host_bodies(texts, vcf)
        per = []
        for s, body in zip(stems, bodies):
            hyp = [p for p in vb_fe.parse_block(body or "", keep_pau=True)
                   if p is not vb_fe.BREAK]
            if refs[s]:
                per.append(edit_rate(refs[s], hyp))
        return np.array(per), texts

    print(f"  {'condition':<24s} {'median PER':>11s} {'mean':>7s} {'p90':>7s}")
    base, base_txt = run(None)
    print(f"  {'prose, no prompt':<24s} {100*np.median(base):10.1f}% "
          f"{100*base.mean():6.1f}% {100*np.percentile(base,90):6.1f}%")
    cond, cond_txt = run(PROMPT)
    print(f"  {'prose, CRS prompt':<24s} {100*np.median(cond):10.1f}% "
          f"{100*cond.mean():6.1f}% {100*np.percentile(cond,90):6.1f}%")
    d = np.median(cond) - np.median(base)
    print(f"\n  conditioning: {100*d:+.1f}pp median "
          f"({'better' if d < 0 else 'WORSE' if d > 0 else 'no change'})")

    # ⚠ A prompt can be echoed into the output. Check for it rather than
    # trusting the aggregate.
    pw = set(re.findall(r"[a-z]+", PROMPT.lower()))
    leaked = sum(1 for b, c in zip(base_txt, cond_txt)
                 if len(set(re.findall(r"[a-z]+", c.lower())) - pw)
                 < len(set(re.findall(r"[a-z]+", b.lower())) - pw) - 3)
    print(f"  prompt-echo suspects: {leaked}/{len(cond_txt)}")

    json.dump([{"stem": s, "per_base": float(b), "per_cond": float(c),
                "base": bt, "cond": ct}
               for s, b, c, bt, ct in zip(stems, base, cond, base_txt,
                                          cond_txt)],
              open(DATA / "vb_proseceiling.json", "w", encoding="utf-8"),
              indent=1)
    print(f"  wrote {DATA / 'vb_proseceiling.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
