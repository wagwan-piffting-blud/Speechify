"""Per-word phones and the units spfy plays (Speechify 2 mode off) for TEXT on a voice folder, with each slot's emit
position, so a vendor/spfy first-difference sample can be read as word / phone / unit.
  python slot_words.py VOICE_DIR "TEXT" [--synth PATH] [--env K=V ...]"""
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

SYNTH = "/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth"


def arg(name, default=None):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def main():
    vd, text = sys.argv[1], sys.argv[2]
    extra = dict(e.split("=", 1) for i, e in enumerate(sys.argv) if i and sys.argv[i - 1] == "--env")
    base = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    with tempfile.TemporaryDirectory() as td:
        tf, dump = Path(td) / "t.txt", Path(td) / "d.ndjson"
        tf.write_text(text, encoding="utf-8")
        r = subprocess.run([arg("--synth", SYNTH), "-s", "--no-update-check", "--no-s2m", "-f", str(tf), vd,
                            str(Path(td) / "o.wav")], capture_output=True, text=True,
                           env={**base, **extra, "SPFY_UID_DUMP": str(dump), "SPFY_FE_RAW_DUMP": "1"})
        ev = [json.loads(ln) for ln in dump.read_text().splitlines()]
    raw = " ".join(ln for ln in r.stderr.splitlines() if ln.startswith("[fe-raw]"))
    words = [(w, re.findall(r"([a-z]+)\(p", body))
             for w, body in re.findall(r"<([^\s>]+) \([^)]*\)[^\[]*\[(.*?)\] >", raw)]
    picks = sorted((e for e in ev if e["t"] == "pick"), key=lambda e: (e["phrase"], e["slot"]))
    centre = {(e["phrase"], e["slot"]): e["phone"] for e in ev if e["t"] == "cands"}
    first = {}
    for e in ev:
        if e["t"] == "emit":
            k = (e["phrase"], e["slot"])
            first[k] = min(first.get(k, e["out"]), e["out"])
    pau = None
    sp = []
    for p in picks:
        c = centre.get((p["phrase"], p["slot"]), -1)
        if pau is None:
            pau = {c & ~1, c | 1}
        if c not in pau:
            sp.append(p)
    k = 0
    for w, ph in words:
        cells = []
        for q in ph:
            for h in "12":
                if k < len(sp):
                    p = sp[k]
                    cells.append(f"{q}{h}:{p['uid']}@{first.get((p['phrase'], p['slot']), '-')}"
                                 f"[{p['phrase']}.{p['slot']}]")
                k += 1
        print(f"{w:16s} " + "  ".join(cells))


if __name__ == "__main__":
    main()
