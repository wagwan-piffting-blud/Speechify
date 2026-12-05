"""Vendor (running server) vs spfy under several SPFY_* arms for a list of texts, plain mode.
  python vendor_texts_ab.py VOICE_DIR "label=K=V,..." [...] -- "TEXT" ["TEXT" ...]"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path("/home/wags/Documents/Speechify")
SYNTH = "/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth"


def main():
    vd = sys.argv[1]
    cut = sys.argv.index("--")
    arms = []
    for a in sys.argv[2:cut]:
        lb, _, kv = a.partition("=")
        arms.append((lb, dict(x.split("=", 1) for x in kv.split(",") if x)))
    texts = sys.argv[cut + 1:]
    base = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        print("  ".join(f"{lb:>8s}" for lb, _ in arms))
        for i, t in enumerate(texts):
            tf, v = td / f"t{i}.txt", td / f"v{i}.wav"
            tf.write_text(t, encoding="utf-8")
            subprocess.run([str(REPO / "bin" / "spfy_dumpwav"), "-f", str(tf), str(v)], capture_output=True, cwd=REPO)
            row = []
            for lb, env in arms:
                s = td / f"s{i}_{lb}.wav"
                subprocess.run([SYNTH, "-s", "--no-update-check", "--no-s2m", "-f", str(tf), vd, str(s)],
                               capture_output=True, cwd=REPO, env={**base, **env})
                row.append("SAME" if v.exists() and s.exists() and v.read_bytes() == s.read_bytes() else "diff")
            print("  ".join(f"{r:>8s}" for r in row) + f"  {t[:80]}")


if __name__ == "__main__":
    main()
