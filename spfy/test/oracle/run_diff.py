"""Where two SPFY_* arms batch a render's path differently (emit 'run'/'k'), s2m 16 kHz.
  python run_diff.py VOICE_DIR TEXT_FILE "K=V,..." """
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

SYNTH = "/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth"


def emits(vd, tf, env, td, tag):
    dump = Path(td) / f"{tag}.ndjson"
    base = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    subprocess.run([SYNTH, "-s", "--no-update-check", "--s2m", "--16k", "-f", tf, vd, str(Path(td) / f"{tag}.wav")],
                   capture_output=True, env={**base, **env, "SPFY_UID_DUMP": str(dump)})
    return [json.loads(ln) for ln in dump.read_text().splitlines() if '"emit"' in ln]


def main():
    vd, tf = sys.argv[1], sys.argv[2]
    env = dict(x.split("=", 1) for x in sys.argv[3].split(",") if x)
    with tempfile.TemporaryDirectory() as td:
        a = emits(vd, tf, {}, td, "a")
        b = emits(vd, tf, env, td, "b")
    kb = {(e["phrase"], e["slot"]): e for e in b}
    n = 0
    for e in a:
        o = kb.get((e["phrase"], e["slot"]))
        if o is None or (o["run"], o["k"]) != (e["run"], e["k"]):
            n += 1
            if n <= 12:
                print(f"  {e['out'] / 16000:7.2f}s phrase {e['phrase']} slot {e['slot']} uid {e['uid']}: "
                      f"default run {e['run']} k {e['k']} | arm run {o and o['run']} k {o and o['k']}")
    print(f"{n} emits batched differently")


if __name__ == "__main__":
    main()
