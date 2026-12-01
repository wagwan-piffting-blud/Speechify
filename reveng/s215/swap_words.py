"""A text rendered in 2.1.5 mode with OTHER units put in for several words (SPFY_S215_SWAP), to hear inside the
sentence what a vote says 2.1.5 played.
  python swap_words.py SYNTH OUT.wav TEXT_FILE "WORD=u,u,-,...;WORD=..." VOICE_ARG [VOICE_ARG ...] [--model M.s215]
     one unit per half-phone of the word, "-" keeps the selector's pick; WORD is the front-end word, first occurrence
     (WORD#2 = second). VOICE_ARGs as given to spfy_synth before the text. The text must be one stretch for the engine
     (slot numbers restart otherwise): a single sentence or a short passage."""
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path


def main():
    synth, out, text_f, spec = sys.argv[1], sys.argv[2], Path(sys.argv[3]), sys.argv[4]
    rest = sys.argv[5:]
    model = ""
    if "--model" in rest:
        k = rest.index("--model")
        model = rest[k + 1]
        del rest[k:k + 2]
    text = " ".join(text_f.read_text().split())
    env = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    if model:
        env["SPFY_S215_MODEL"] = model
    cmd = [synth, "--no-update-check", *rest, text]
    with tempfile.TemporaryDirectory() as td:
        d = Path(td) / "d.txt"
        r = subprocess.run(cmd + [str(Path(td) / "o.wav")], capture_output=True, text=True, env={**env, "SPFY_S215_DUMP": str(d)}, cwd="/home/wags/Documents/Speechify")
        tagged = [ln for ln in r.stderr.splitlines() if "tagged" in ln and "<" in ln]
        if not tagged or not d.exists():
            print(r.stderr[-800:])
            return
        own = [int(ln.split()[1]) for ln in d.read_text().splitlines()]
        words, n = [], 0
        for t in re.findall(r"<[^>]*>", tagged[-1]):
            ph = re.findall(r"([a-z]+)\(p", t)
            words.append((t[1:].split()[0].lower(), n, ph))
            n += len(ph)
        if 2 * n != len(own):
            print(f"the text is {len(own)} half-phones in the dump but {2 * n} in the last front-end line: more than one stretch; give one sentence")
            return
        lines = []
        for item in spec.split(";"):
            w, us = item.split("=")
            w, nth = (w.split("#") + ["1"])[:2]
            hits = [x for x in words if x[0] == w.lower()]
            if len(hits) < int(nth):
                print(f"'{w}' is not there {nth} times")
                return
            _, p0, ph = hits[int(nth) - 1]
            us = us.split(",")
            if len(us) != 2 * len(ph):
                print(f"'{w}' has {2 * len(ph)} half-phones ({' '.join(ph)}), {len(us)} units given")
                return
            lines += [f"{2 * p0 + k} {u}\n" for k, u in enumerate(us) if u != "-"]
            print(f"   {w} ({' '.join(ph)}): selector {own[2 * p0:2 * p0 + 2 * len(ph)]} -> {us}")
        sw = Path(td) / "swap.txt"
        sw.write_text("".join(lines))
        subprocess.run(cmd + [out], capture_output=True, text=True, env={**env, "SPFY_S215_SWAP": str(sw)}, cwd="/home/wags/Documents/Speechify")
        print(f"{out} written")


if __name__ == "__main__":
    main()
