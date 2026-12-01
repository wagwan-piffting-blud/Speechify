"""A sentence rendered by the learned selector with OTHER units put in for one word (SPFY_S215_SWAP): to hear, inside
the sentence and through the engine's own joins, what e.g. the archive vote says 2.1.5 played there.
  python word_swap.py SYNTH VOICE_DIR MODEL.s215 "TEXT" WORD OUT.wav [UNIT ...]
     VOICE_DIR holds NAME.vin, NAME16.vdb (or NAME8.vdb), NAME.vcf; WORD = the front-end word (first occurrence);
     one UNIT per half-phone of the word, "-" keeps the selector's pick; no UNITs = the selector's own render.
     SYNTH must be a build with SPFY_S215_SWAP (2026-11-28: /home/wags/ctmp/spfy_build_s215spr/src/cli/spfy_synth)."""
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path


def main():
    synth, vd, model, text, word, out = sys.argv[1], Path(sys.argv[2]), sys.argv[3], sys.argv[4], sys.argv[5].lower(), sys.argv[6]
    want = sys.argv[7:]
    vin = next(vd.glob("*.vin"))
    vdb = next(iter(sorted(vd.glob("*16.vdb"))), None) or next(vd.glob("*.vdb"))
    # SPFY_WSOLA_* (how the engine renders joins) is passed on, for join experiments; every other SPFY_ variable is dropped
    base = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_") or k.startswith("SPFY_WSOLA_")}
    cmd = [synth, "-v", str(vin), str(vdb), str(vin.with_suffix(".vcf")), text]
    with tempfile.TemporaryDirectory() as td:
        d = Path(td) / "d.txt"
        r = subprocess.run(cmd + [str(Path(td) / "o.wav")], capture_output=True, text=True, env={**base, "SPFY_S215_MODEL": model, "SPFY_S215_DUMP": str(d)},
                           cwd="/home/wags/Documents/Speechify")
        tagged = [ln for ln in r.stderr.splitlines() if "tagged" in ln and "<" in ln]
        if not tagged or not d.exists():
            print(r.stderr[-800:])
            return
        p0, n, ph = None, 0, []
        for t in re.findall(r"<[^>]*>", tagged[-1]):
            if t[1:].split()[0].lower() == word and p0 is None:
                p0, ph = n, re.findall(r"([a-z]+)\(p", t)
            n += t.count("(p")
        if p0 is None:
            print(f"'{word}' is not among the front end's words")
            return
        picks = [int(ln.split()[1]) for ln in d.read_text().splitlines()]
        own = picks[2 * p0:2 * p0 + 2 * len(ph)]
        if want and len(want) != len(own):
            print(f"'{word}' has {len(own)} half-phones ({' '.join(ph)}), {len(want)} units given")
            return
        use = [o if w == "-" else int(w) for o, w in zip(own, want)] if want else own
        sw = Path(td) / "swap.txt"
        sw.write_text("".join(f"{2 * p0 + k} {u}\n" for k, u in enumerate(use)))
        d2 = Path(td) / "d2.txt"
        r = subprocess.run(cmd + [out], capture_output=True, text=True, cwd="/home/wags/Documents/Speechify",
                           env={**base, "SPFY_S215_MODEL": model, "SPFY_S215_SWAP": str(sw), "SPFY_S215_DUMP": str(d2)})
        got = [int(ln.split()[1]) for ln in d2.read_text().splitlines()][2 * p0:2 * p0 + 2 * len(ph)] if d2.exists() else []
        print(f"{out}: '{word}' ({' '.join(ph)}) selector {own} -> played {got}" + ("" if got == use else "   SWAP NOT APPLIED"))


if __name__ == "__main__":
    main()
