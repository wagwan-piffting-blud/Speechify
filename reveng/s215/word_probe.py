"""One word of one sentence under the learned selector: what it picks for each half-phone of the word, and where
given units (e.g. what many off-air recordings agree 2.1.5 played) stand among its candidates.
  python word_probe.py SYNTH VOICE_DIR MODEL.s215 "TEXT" WORD [UNIT ...]
     VOICE_DIR holds NAME.vin, NAME8.vdb or NAME16.vdb, NAME.vcf; WORD = the front-end word (first occurrence)"""
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path


def main():
    synth, vd, model, text, word = sys.argv[1], Path(sys.argv[2]), sys.argv[3], sys.argv[4], sys.argv[5].lower()
    want = [int(u) for u in sys.argv[6:]]
    vin = next(vd.glob("*.vin"))
    vdb = next(iter(sorted(vd.glob("*8.vdb"))), None) or next(vd.glob("*.vdb"))
    env = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    with tempfile.TemporaryDirectory() as td:
        d, c = Path(td) / "d.txt", Path(td) / "c.txt"
        r = subprocess.run([synth, "-v", str(vin), str(vdb), str(vin.with_suffix(".vcf")), text, str(Path(td) / "o.wav")], capture_output=True, text=True,
                           env={**env, "SPFY_S215_MODEL": model, "SPFY_S215_DUMP": str(d), "SPFY_S215_DUMP_CANDS": str(c)}, cwd="/home/wags/Documents/Speechify")
        tagged = [ln for ln in r.stderr.splitlines() if "tagged" in ln and "<" in ln]
        if not tagged or not d.exists():
            print(r.stderr[-800:])
            return
        toks = re.findall(r"<[^>]*>", tagged[-1])
        p0 = None
        n = 0
        for t in toks:
            k = t.count("(p")
            if t[1:].split()[0].lower() == word and p0 is None:
                p0, ph = n, re.findall(r"([a-z]+)\(p", t)
            n += k
        if p0 is None:
            print(f"'{word}' is not among the front end's words: " + " ".join(t[1:].split()[0] for t in toks))
            return
        picks = [int(ln.split()[1]) for ln in d.read_text().splitlines()]
        cands = {}
        for ln in c.read_text().splitlines():
            if ln[0] != "#":
                a = ln.split()
                cands.setdefault(int(a[0]), []).append((float(a[2]) + float(a[3]), int(a[1])))
        print(f"front end: {[t for t in toks if t[1:].split()[0].lower() == word][0]}")
        for k in range(2 * len(ph)):
            s = 2 * p0 + k
            cl = sorted(cands.get(s, []))
            ids = [u for _, u in cl]
            txt = f"   half-phone {k} ({ph[k // 2]}): the selector picks {picks[s]}; {len(cl)} candidates"
            for u in want:
                if u in ids:
                    txt += f"; unit {u} is candidate {ids.index(u) + 1} by landing + unit cost"
            print(txt)
        absent = [u for u in want if all(u not in [x for _, x in cands.get(2 * p0 + k, [])] for k in range(2 * len(ph)))]
        if absent:
            print(f"   NOT among the candidates of any of the word's half-phones: {absent}")


if __name__ == "__main__":
    main()
