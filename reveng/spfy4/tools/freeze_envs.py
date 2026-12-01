"""Regenerate reveng/spfy4/PYTHON_ENVS.md: every Python environment on this machine, its version, which of the
packages these tools lean on it has, and its full package list.
  python freeze_envs.py [OUT.md]
Environments: the system python3, every ~/.venvs/<name>, every pipx venv."""
import json
import socket
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE.parent / "PYTHON_ENVS.md"
KEY = ["numpy", "scipy", "parselmouth", "soundfile", "pyworld", "librosa", "torch", "torchaudio", "transformers",
       "tqdm", "matplotlib", "sklearn", "faster_whisper", "pydub", "numba", "onnxruntime", "pefile", "capstone",
       "frida"]
PROBE = """import importlib.metadata as m, importlib.util as u, json, sys
keys = json.loads(sys.argv[1])
d = sorted({(x.metadata['Name'] or '?', x.version) for x in m.distributions()}, key=lambda t: t[0].lower())
print(json.dumps({'version': sys.version.split()[0], 'has': [k for k in keys if u.find_spec(k)],
                  'dists': [f'{n}=={v}' for n, v in d]}))"""


def interpreters():
    home = Path.home()
    found = [Path("/usr/bin/python3")]
    found += sorted(home.glob(".venvs/*/bin/python"))
    found += sorted(home.glob(".local/share/pipx/venvs/*/bin/python"))
    return [p for p in found if p.exists()]


def main():
    parts = [f"# Python environments on {socket.gethostname()}\n",
             "GENERATED. Regenerate after installing anything:\n"
             "`/home/wags/.venvs/speechify/bin/python reveng/spfy4/tools/freeze_envs.py`.\n"
             "The speechify venv is the one every tool in this tree expects.\n"]
    for py in interpreters():
        r = subprocess.run([str(py), "-c", PROBE, json.dumps(KEY)], capture_output=True, text=True)
        if r.returncode != 0:
            parts.append(f"## `{py}`\n\nprobe failed: {r.stderr.strip()[-300:]}\n")
            continue
        info = json.loads(r.stdout)
        parts.append(f"## `{py}`\n\npython {info['version']}\n"
                     f"HAS: {', '.join(info['has']) or '(none of the key packages)'}\n\n"
                     "```\n" + "\n".join(info["dists"]) + "\n```\n")
    OUT.write_text("\n".join(parts), encoding="utf-8")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
