"""A text rendered in 2.1.5 mode with other units put in at a place found by its SOUNDS (works where the text has
inline marks such as \\!p250 and the engine prints no front-end line for swap_words.py to read).
  S215_VD=VOICE python swap_sounds.py SYNTH OUT.wav "TEXT" "ng f er" 1 UNIT,UNIT,... VOICE_ARG [VOICE_ARG ...]
     "ng f er" 1: the first place the played sounds run ng, f, er; the units replace the half-phones from sound 1 of
     that run (the f) on. Without units ("-"): the selector's own render, and what it plays there is printed."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from ccos_cmp import load
from rank_fit import Voice
from tom_choice import VD


def main():
    synth, out, text, seq, off, units = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4].split(), int(sys.argv[5]), sys.argv[6]
    rest = sys.argv[7:]
    model = ""
    if "--model" in rest:
        k = rest.index("--model")
        model = rest[k + 1]
        del rest[k:k + 2]
    vo = Voice(VD)
    labels, _ = load(next(VD.glob("*.vin")))
    env = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    if model:
        env["SPFY_S215_MODEL"] = model
    cmd = [synth, "--no-update-check", *rest, text]
    with tempfile.TemporaryDirectory() as td:
        d = Path(td) / "d.txt"
        subprocess.run(cmd + [out], capture_output=True, text=True, env={**env, "SPFY_S215_DUMP": str(d)}, cwd="/home/wags/Documents/Speechify")
        own = [int(ln.split()[1]) for ln in d.read_text().splitlines()]
        ph = [labels[int(vo.phone_center[u])] if u >= 0 else "?" for u in own[0::2]]
        at = next((k for k in range(len(ph) - len(seq) + 1) if ph[k:k + len(seq)] == seq), None)
        if at is None:
            print(f"the sounds {' '.join(seq)} are not played in a row; played: {' '.join(ph)}")
            return
        s0 = 2 * (at + off)
        if units == "-":
            print(f"{out}: the selector plays {own[s0:s0 + 2 * (len(seq) - off)]} there")
            return
        us = [int(x) for x in units.split(",")]
        sw = Path(td) / "swap.txt"
        sw.write_text("".join(f"{s0 + k} {u}\n" for k, u in enumerate(us)))
        subprocess.run(cmd + [out], capture_output=True, text=True, env={**env, "SPFY_S215_SWAP": str(sw)}, cwd="/home/wags/Documents/Speechify")
        print(f"{out}: {own[s0:s0 + len(us)]} -> {us}")


if __name__ == "__main__":
    main()
