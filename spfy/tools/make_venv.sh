#!/usr/bin/env bash
# Python environment for the Speechify tooling on Debian: a uv venv at ~/.venvs/speechify (put first on PATH in
# ~/.zshrc so python / python3 / #!/usr/bin/env python3 resolve to it). torch comes from the cu124 index: the NVIDIA
# 550 driver tops out at CUDA 12.4, newer default wheels would not see the GPU. audioop-lts restores the audioop
# module Python 3.13 removed.
#   ./make_venv.sh            (idempotent: re-run to add/upgrade)
set -euo pipefail
VENV="${VENV:-$HOME/.venvs/speechify}"
PY="$VENV/bin/python"
[[ -x "$PY" ]] || uv venv "$VENV" --python /usr/bin/python3
uv pip install --python "$PY" \
    numpy scipy soundfile tqdm praat-parselmouth pyworld matplotlib scikit-learn librosa numba \
    pefile capstone audioop-lts psutil pyyaml flask faster-whisper nltk wordfreq pypdf phonemizer frida
uv pip install --python "$PY" torch==2.6.0 torchaudio==2.6.0 --index-url https://download.pytorch.org/whl/cu124
uv pip install --python "$PY" torchcrepe
"$PY" "$(dirname "$0")/venv_check.py"
