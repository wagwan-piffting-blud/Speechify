"""Per-word units spfy plays in Speechify 2 mode (16 kHz) for TEXT, to check against the voice's .s2m pins.
  python s2m_words.py VOICE_DIR "TEXT" [K=V ...]   (extra SPFY_* env as K=V)"""
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

SYNTH = "/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth"


def main():
    vd, text = sys.argv[1], sys.argv[2]
    extra = dict(a.split("=", 1) for a in sys.argv[3:])
    base = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    with tempfile.TemporaryDirectory() as td:
        tf, dump = Path(td) / "t.txt", Path(td) / "d.ndjson"
        tf.write_text(text, encoding="utf-8")
        r = subprocess.run([SYNTH, "-s", "--no-update-check", "--s2m", "--16k", "-f", str(tf), vd,
                            str(Path(td) / "o.wav")], capture_output=True, text=True,
                           env={**base, **extra, "SPFY_UID_DUMP": str(dump), "SPFY_FE_RAW_DUMP": "1"})
        ev = [json.loads(ln) for ln in dump.read_text().splitlines()]
    raw = " ".join(ln for ln in r.stderr.splitlines() if ln.startswith("[fe-raw]"))
    words = [(w, re.findall(r"([a-z]+)\(p", body))
             for w, body in re.findall(r"<([^\s>]+) \([^)]*\)[^\[]*\[(.*?)\] >", raw)]
    picks = sorted((e for e in ev if e["t"] == "pick"), key=lambda e: (e["phrase"], e["slot"]))
    centre = {(e["phrase"], e["slot"]): e["phone"] for e in ev if e["t"] == "cands"}
    pau, sp = None, []
    for p in picks:
        c = centre.get((p["phrase"], p["slot"]), -1)
        if pau is None:
            pau = {c & ~1, c | 1}
        if c not in pau:
            sp.append(p)
    k = 0
    for w, ph in words:
        n = 2 * len(ph)
        print(f"{w:14s} {' '.join(str(p['uid']) for p in sp[k:k + n])}")
        k += n
    print("all picks:", " ".join(str(p["uid"]) for p in picks))


if __name__ == "__main__":
    main()
