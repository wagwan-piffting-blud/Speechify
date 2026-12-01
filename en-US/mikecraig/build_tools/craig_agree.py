"""How much of the recording audio Craig played does MikeCraig play for the same text? Each Craig clip and a MikeCraig
render of its text are traced into Mike's recordings (craig_trace.py); every 25 ms of recording time that a run covers
becomes a (recording, bucket) cell. Agreement = share of Craig's cells that MikeCraig's render covers too. Control:
each Craig clip against the render of a different clip's text.
  python craig_agree.py HAY.npz OUT_DIR CLIP.wav=TEXT_FILE [CLIP.wav=TEXT_FILE ...] [--voice VOICE_DIR]
--voice (default en-US/mikecraig) and a matching haystack measure any native voice the same way, e.g. CrysMara
against Donna's clips in crystal.npz."""
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PY = "/home/wags/.venvs/speechify/bin/python"
SYNTH = "/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth"
VOICE = HERE.parent
BUCKET = 0.025


def cells(row, key):
    out = set()
    for t in row[key]["top_runs"]:
        if t["n"] < 3:
            continue
        span = 0.100 + (t["n"] - 1) * BUCKET
        b0 = int(round(t["rec_s"] / BUCKET))
        out |= {(t["rec"], b) for b in range(b0, b0 + int(round(span / BUCKET)))}
    return out


def main():
    hay, out = sys.argv[1], Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    args = sys.argv[3:]
    voice = VOICE
    if "--voice" in args:
        k = args.index("--voice")
        voice = Path(args[k + 1])
        args = args[:k] + args[k + 2:]
    key = Path(hay).stem
    pairs = [a.split("=", 1) for a in args]
    renders = []
    for clip, txt in pairs:
        r = out / f"{voice.name}_{Path(clip).stem}.wav"
        subprocess.run([SYNTH, "-s", "--no-update-check", "--no-s2m", "-f", txt, str(voice), str(r)], check=True,
                       capture_output=True)
        renders.append(str(r))
    clips = [c for c, _ in pairs]
    res = out / "trace.json"
    subprocess.run([PY, str(HERE / "craig_trace.py"), "match", str(res), hay, "--"] + clips + renders, check=True,
                   capture_output=True)
    rows = {r["clip"]: r for r in json.loads(res.read_text())}
    report = []
    n = len(clips)
    for i, c in enumerate(clips):
        cc = cells(rows[c], key)
        same = cells(rows[renders[i]], key)
        other = cells(rows[renders[(i + 1) % n]], key) if n > 1 else set()
        report.append({"clip": Path(c).name, "craig_cells": len(cc), "agree": round(len(cc & same) / max(1, len(cc)), 3),
                       "control": round(len(cc & other) / max(1, len(cc)), 3)})
        print(f"{Path(c).name:14} clip covers {len(cc):4} cells; {voice.name} same text {report[-1]['agree']:.1%}, "
              f"other text (control) {report[-1]['control']:.1%}")
    tot = sum(r["craig_cells"] for r in report)
    agree = sum(r["agree"] * r["craig_cells"] for r in report) / max(1, tot)
    ctl = sum(r["control"] * r["craig_cells"] for r in report) / max(1, tot)
    print(f"all: {agree:.1%} of the clips' traced recording time is played by {voice.name} for the same text "
          f"(control {ctl:.1%})")
    (out / "agree.json").write_text(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
