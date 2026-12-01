"""Shortest word prefix of TEXT where spfy (Speechify 2 mode forced off) stops matching the real 3.0.5 engine byte for
byte, for one voice folder under en-US/. Points the vendor server at the voice (server_ctl.use), renders each prefix
through bin/spfy_dumpwav (vendor) and spfy_synth --no-s2m (ours), and binary-searches the word count. Then prints the
first differing sample of the minimal failing prefix and the spfy unit emitted there (SPFY_UID_DUMP emit events).
  python vendor_bisect.py VOICE "TEXT" [--synth PATH] [--keep DIR]"""
import json
import os
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE))
import server_ctl  # noqa: E402

DUMPWAV = REPO / "bin" / "spfy_dumpwav"
SYNTH = "/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth"


def arg(name, default=None):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def pcm(path):
    with wave.open(str(path), "rb") as w:
        return np.frombuffer(w.readframes(w.getnframes()), dtype="<i2"), w.getframerate()


def render(voice, text, d, tag, synth):
    tf = d / f"{tag}.txt"
    tf.write_text(text, encoding="utf-8")
    v, s, dump = d / f"{tag}_vendor.wav", d / f"{tag}_spfy.wav", d / f"{tag}_spfy.ndjson"
    subprocess.run([str(DUMPWAV), "-f", str(tf), str(v)], capture_output=True, cwd=REPO)
    env = {k: x for k, x in os.environ.items() if not k.startswith("SPFY_")}
    subprocess.run([synth, "-s", "--no-update-check", "--no-s2m", "-f", str(tf), f"en-US/{voice}", str(s)],
                   capture_output=True, cwd=REPO, env={**env, "SPFY_UID_DUMP": str(dump)})
    return v, s, dump


def differs(v, s):
    if not (v.exists() and s.exists()):
        return True
    return v.read_bytes() != s.read_bytes()


def main():
    voice, text = sys.argv[1], sys.argv[2]
    synth = arg("--synth", SYNTH)
    words = text.split()
    if not server_ctl.use(voice):
        sys.exit("vendor server did not come up")
    keep = arg("--keep")
    d = Path(keep) if keep else Path(tempfile.mkdtemp(prefix="vbisect_"))
    d.mkdir(parents=True, exist_ok=True)
    full = render(voice, text, d, "full", synth)
    if not differs(full[0], full[1]):
        print(f"{voice}: whole text is BYTE-IDENTICAL; nothing to bisect")
        return
    lo, hi = 0, len(words)
    while hi - lo > 1:
        mid = (lo + hi) // 2
        v, s, _ = render(voice, " ".join(words[:mid]), d, f"p{mid}", synth)
        if differs(v, s):
            hi = mid
        else:
            lo = mid
        print(f"  prefix {mid:3d} words: {'DIFFERS' if differs(v, s) else 'identical'}", flush=True)
    v, s, dump = render(voice, " ".join(words[:hi]), d, f"p{hi}", synth)
    x, sr = pcm(v)
    y, _ = pcm(s)
    n = min(len(x), len(y))
    idx = np.nonzero(x[:n] != y[:n])[0]
    first = int(idx[0]) if len(idx) else n
    print(f"minimal failing prefix ({hi} words): {' '.join(words[:hi])!r}")
    print(f"  vendor {len(x)} vs spfy {len(y)} samples; first diff at sample {first} ({first / sr:.3f} s); "
          f"last matching word: {words[hi - 1]!r}")
    ev = [json.loads(ln) for ln in dump.read_text().splitlines()] if dump.exists() else []
    emits = sorted((e for e in ev if e.get("t") == "emit"), key=lambda e: e["out"])
    before = [e for e in emits if e["out"] <= first]
    for e in (before[-3:] + [e for e in emits if e["out"] > first][:2]):
        mark = "  <== first diff inside this unit" if e is (before[-1] if before else None) else ""
        print(f"  emit out={e['out']:7d} uid={e.get('uid')} phrase={e.get('phrase')} slot={e.get('slot')}"
              f" {({k: e[k] for k in e if k not in ('t', 'out', 'uid', 'phrase', 'slot')})}{mark}")
    print(f"files: {d}")


if __name__ == "__main__":
    main()
