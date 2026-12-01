"""The clean WXN99 broadcast-cycle recording (2026-11-29, from the user) cut into its speakers' parts as clean clips:
8 kHz mono wav + text per part, in a clip folder per voice, for the front end, the word aligner and the unit decoder.
Tom reads everything but the near-shore marine forecast, which Donna reads.
  python prep_new_clean.py SRC_16K.wav TRANSCRIPT.txt OUT_ROOT
  -> OUT_ROOT/tom/wxn99_cycle_a.{wav,txt}, wxn99_cycle_b.{wav,txt}; OUT_ROOT/donna/wxn99_nearshore.{wav,txt}
Cut times are the middles of the silences around the speaker changes (347.28-348.30 s and 407.09-410.16 s)."""
import re
import subprocess
import sys
from pathlib import Path

CUTS = (347.8, 408.6)
DONNA_FROM = "Here is a near shore forecast"
TOM_AGAIN = "Thanks for listening"


def norm(t):
    t = re.sub(r"\b(\d{1,2})\.(\d{2}) ([ap])\.m\.?", lambda m: f"{m[1]}:{m[2]} {m[3].upper()}M", t)
    t = re.sub(r"\b(\d{1,2})(\d{2}) ([ap])\.m\.?", lambda m: f"{m[1]}:{m[2]} {m[3].upper()}M", t)
    t = re.sub(r"\b(\d{1,2}) ([ap])\.m\.?", lambda m: f"{m[1]} {m[2].upper()}M", t)
    t = t.replace("WXN-99", "WXN 99").replace(" MHz", " megahertz").replace("%", " percent")
    t = re.sub(r"([AP]M)\s+([A-Z])", lambda m: f"{m[1]} {m[2]}" if m[2] in "E" else f"{m[1]}. {m[2]}", t)
    return " ".join(t.split())


def main():
    src, text, out = sys.argv[1], " ".join(Path(sys.argv[2]).read_text().split()), Path(sys.argv[3])
    i = text.index(DONNA_FROM)
    j = text.index(TOM_AGAIN, i)
    parts = [("tom", "wxn99_cycle_a", text[:i], 0.0, CUTS[0]), ("donna", "wxn99_nearshore", text[i:j], CUTS[0], CUTS[1]),
             ("tom", "wxn99_cycle_b", text[j:], CUTS[1], None)]
    for who, stem, t, a, b in parts:
        d = out / who
        d.mkdir(parents=True, exist_ok=True)
        cut = ["-ss", str(a)] + (["-to", str(b)] if b is not None else [])
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *cut, "-i", src, "-ac", "1", "-ar", "8000", "-c:a", "pcm_s16le", str(d / f"{stem}.wav")], check=True)
        (d / f"{stem}.txt").write_text(norm(t) + "\n")
        print(f"{d / stem}: {len(t.split())} words, {a:.1f}-{b if b is not None else 'end'} s")


if __name__ == "__main__":
    main()
