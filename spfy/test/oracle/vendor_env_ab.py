"""Byte-compare spfy (Speechify 2 mode off) against vendor WAVs under different SPFY_* environments.
  python vendor_env_ab.py VOICE_DIR "label=K=V,K=V" ... -- TEXT_FILE:VENDOR.wav [TEXT_FILE:VENDOR.wav ...]
A label with nothing after '=' is the plain build ("base=")."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

SYNTH = "/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth"


def main():
    vd = sys.argv[1]
    cut = sys.argv.index("--")
    arms = []
    for a in sys.argv[2:cut]:
        label, _, kv = a.partition("=")
        arms.append((label, dict(x.split("=", 1) for x in kv.split(",") if x)))
    cases = [c.split(":", 1) for c in sys.argv[cut + 1:]]
    base = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    with tempfile.TemporaryDirectory() as td:
        for label, env in arms:
            res = []
            for tf, vendor in cases:
                out = Path(td) / "o.wav"
                subprocess.run([SYNTH, "-s", "--no-update-check", "--no-s2m", "-f", tf, vd, str(out)],
                               capture_output=True, env={**base, **env})
                res.append("SAME" if out.read_bytes() == Path(vendor).read_bytes() else "diff")
            print(f"{label:24s} " + "  ".join(f"{Path(t).stem}:{r}" for (t, _), r in zip(cases, res)))


if __name__ == "__main__":
    main()
