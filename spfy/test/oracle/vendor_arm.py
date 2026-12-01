"""Does a steered/pinned spfy render reproduce the vendor byte for byte? For each ARM (an s2x steer row or s2m pin
row), renders TEXT with ONLY that table active (Speechify 2 mode on, the voice's own tables replaced) and compares
to VENDOR.wav: identical, or the first differing sample. Also prints the units spfy played for WORD in that arm.
  python vendor_arm.py VOICE_DIR VENDOR.wav "TEXT" WORD "steer:<row>" "pin:<row>" ...
Rows use the table syntax: "word prev next =uid ..." / "-uid ..." (steer) or "word prev next uid ..." (pin)."""
import json
import os
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

import numpy as np

SYNTH = "/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth"


def pcm(p):
    with wave.open(str(p), "rb") as w:
        return np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")


def main():
    vd, vendor, text, word = sys.argv[1], Path(sys.argv[2]), sys.argv[3], sys.argv[4].lower()
    ref = pcm(vendor)
    base = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        tf, empty = td / "t.txt", td / "empty.tbl"
        tf.write_text(text, encoding="utf-8")
        empty.write_text("", encoding="utf-8")
        for i, a in enumerate(sys.argv[5:]):
            kind, row = a.split(":", 1)
            tbl = td / f"arm{i}.tbl"
            tbl.write_text(row + "\n", encoding="utf-8")
            env = {**base, "SPFY_2_MODE": "1", "SPFY_S2M_PINS": str(tbl if kind == "pin" else empty),
                   "SPFY_S2M_STEER": str(tbl if kind == "steer" else empty), "SPFY_UID_DUMP": str(td / f"d{i}.nd"),
                   "SPFY_FE_RAW_DUMP": "1"}
            out = td / f"arm{i}.wav"
            subprocess.run([SYNTH, "-s", "--no-update-check", "-f", str(tf), vd, str(out)], capture_output=True,
                           env=env)
            y = pcm(out)
            n = min(len(ref), len(y))
            d = np.nonzero(ref[:n] != y[:n])[0]
            same = len(ref) == len(y) and not len(d)
            ev = [json.loads(ln) for ln in (td / f"d{i}.nd").read_text().splitlines()]
            picks = [e["uid"] for e in sorted((e for e in ev if e["t"] == "pick"),
                                              key=lambda e: (e["phrase"], e["slot"]))]
            verdict = "BYTE-IDENTICAL to vendor" if same else (
                f"differs: first at {d[0] if len(d) else n}, {len(y)} vs {len(ref)} samples")
            print(f"[{kind}] {row}\n    -> {verdict}\n    picks: {' '.join(map(str, picks))}")


if __name__ == "__main__":
    main()
