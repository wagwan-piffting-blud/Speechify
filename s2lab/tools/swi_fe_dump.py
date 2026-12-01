#!/usr/bin/env python3
"""Save what Speechify's front end (SWIttsFe-en-US.dll, run by the unmodified spfy_synth) makes of each text.

    swi_fe_dump.py OUT_DIR [--voice DIR] [--jobs N] [--no-crs-times] TEXT.txt ...

Writes OUT_DIR/<stem>.fe: the front end's tagged text (phrases, words, syllables with stress / accent / boundary
tone, phones). `s2lab swi-targets` turns those into target files. Nothing in spfy is changed; the voice only has to
load (the front end is the same DLL for every en-US voice).

The CRS layer is applied first unless --no-crs-times: NWR's CRS handed Speechify clock times as "H:MM", so "AT 501"
is read "five o wun" rather than "five hundred wun" (reveng/s215/donna_census.py crs_times).
"""
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from tqdm import tqdm

SYNTH = "/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth"
VOICE = "/home/wags/Documents/Speechify/en-US/tom"
UNITS = r"(?:FEET|FT|FOOT|MILES?|MI|NM|MB|INCHES|INCH|IN|DEGREES|PERCENT|KNOTS?|KT|MPH|METERS?|YARDS?)"
LEAD = r"(?<!HIGHS )(?<!LOWS )(?<!TEMPERATURE )(?<!TEMPERATURES )\b(AT|UNTIL|BY|BEFORE|AFTER)\s+"


def crs_times(text):
    text = re.sub(LEAD + rf"(\d{{1,2}})([0-5]\d)\b(?!\s*{UNITS}\b)", r"\1 \2:\3", text, flags=re.I)
    return re.sub(LEAD + rf"(\d{{1,2}})\s([0-5]\d)\b(?!\s*{UNITS}\b)", r"\1 \2:\3", text, flags=re.I)


def arg(name, default=None):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def dump(path, out_dir, voice, crs):
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    if crs:
        text = crs_times(text)
    env = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    env["SPFY_FE_RAW_DUMP"] = "1"
    with tempfile.TemporaryDirectory() as td:
        tf = Path(td) / "t.txt"
        tf.write_text(text, encoding="utf-8")
        r = subprocess.run([SYNTH, "-s", "--no-update-check", "-f", str(tf), voice, str(Path(td) / "o.wav")],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
    raw = [ln[len("[fe-raw] "):] for ln in r.stderr.splitlines() if ln.startswith("[fe-raw] ")]
    if not raw:
        return Path(path).stem, False
    (out_dir / f"{Path(path).stem}.fe").write_text("\n".join(raw) + "\n", encoding="utf-8")
    return Path(path).stem, True


def main():
    out_dir = Path(sys.argv[1]).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    voice = arg("--voice", VOICE)
    jobs = int(arg("--jobs", "8"))
    crs = "--no-crs-times" not in sys.argv
    skip = {sys.argv.index(f) + 1 for f in ("--voice", "--jobs") if f in sys.argv}
    texts = [a for i, a in enumerate(sys.argv[2:], 2) if a.endswith(".txt") and i not in skip]
    bad = []
    with ThreadPoolExecutor(jobs) as ex:
        for stem, ok in tqdm(ex.map(lambda p: dump(p, out_dir, voice, crs), texts), total=len(texts)):
            if not ok:
                bad.append(stem)
    print(f"{len(texts) - len(bad)} of {len(texts)} texts dumped to {out_dir}" + (f"; no output: {bad[:8]}" if bad else ""))


if __name__ == "__main__":
    main()
