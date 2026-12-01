#!/usr/bin/env bash
# StyleTTS2 fine-tune, from a bare Runpod pod to a running headless train.
#
# Assumes ONLY that the pod is up, has a GPU, and you can ssh in. Copy this
# script plus the corpus (wavs + text_list.txt from vb_st2corpus.py) to
# /workspace, then run it. Idempotent: every step checks before doing.
#
#   scp -P <port> st2_pod_setup.sh vb_st2phones.py root@<ip>:/workspace/
#   ssh -p <port> root@<ip> 'cd /workspace && ./st2_pod_setup.sh crstom'
#
# ⚠ ON WINDOWS, EVERY ssh/scp NEEDS  MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL='*'
#   or Git Bash rewrites /workspace into C:/Program Files/Git/workspace.
#
# ---------------------------------------------------------------------------
# THE FIVE TRAPS THIS ENCODES. Every one cost time on 2026-08-21.
#
#  1. PEP 668. Ubuntu 24.04 marks the system python externally-managed, so a
#     bare `pip install` refuses. A venv with --system-site-packages is used so
#     the image's CUDA-matched torch is REUSED -- never reinstall torch in the
#     venv or pip may pull a CPU wheel over a working cu128 build.
#  2. ONE BAD PACKAGE ABORTS THE WHOLE INSTALL. `monotonic-align` has no wheel
#     and needs cython+numpy at build time; listing it alongside everything else
#     meant NOTHING installed. Build tools first, bulk second, it last.
#  3. `pandas` is imported by meldataset.py and is NOT in requirements.txt.
#  4. torch >= 2.6 defaults torch.load(weights_only=True) and StyleTTS2's
#     checkpoints predate it -- ASR/JDC/PLBERT all fail to load. Patched in the
#     launcher rather than by editing the repo, so a `git pull` cannot undo it.
#  5. slmadv_params.min_len: the shipped 400 is a PER-SAMPLE floor of 200 mel
#     frames and a CRS corpus medians ~216, so the joint phase silently does
#     nothing. Set 200 in your config. See project_st2_slm_needs_5s_segments.
# ---------------------------------------------------------------------------
set -euo pipefail

VOICE="${1:-crstom}"
WORK="${WORK:-/workspace}"
CORPUS="${CORPUS:-$WORK/st2_${VOICE}}"
CONFIG="${CONFIG:-$WORK/StyleTTS2/Configs/config_${VOICE}.yml}"
VENV="$WORK/st2venv"
LOG="$WORK/train_${VOICE}.log"

echo "== StyleTTS2 setup: voice=$VOICE corpus=$CORPUS"

# --- 1. system packages ----------------------------------------------------
if ! command -v espeak-ng >/dev/null 2>&1; then
    echo "== apt: espeak-ng ffmpeg"
    apt-get update -qq
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq espeak-ng ffmpeg git
fi
espeak-ng --version | head -1

# --- 2. repo ---------------------------------------------------------------
if [ ! -d "$WORK/StyleTTS2" ]; then
    echo "== clone StyleTTS2"
    git clone -q https://github.com/yl4579/StyleTTS2.git "$WORK/StyleTTS2"
fi

# --- 3. venv + deps, in three stages (trap 1 and 2) ------------------------
if [ ! -d "$VENV" ]; then
    echo "== venv (--system-site-packages: reuse the image's CUDA torch)"
    python -m venv --system-site-packages "$VENV"
fi
# shellcheck disable=SC1091
. "$VENV/bin/activate"
if ! python -c "import monotonic_align, phonemizer, pandas" 2>/dev/null; then
    echo "== deps stage 1/3: build tools"
    python -m pip install -q --upgrade pip setuptools wheel cython numpy
    echo "== deps stage 2/3: bulk"
    pip install -q SoundFile torchaudio munch pydub pyyaml librosa nltk \
        matplotlib accelerate transformers einops einops-exts tqdm \
        typing-extensions tensorboard phonemizer pandas \
        "huggingface_hub[hf_xet]"
    echo "== deps stage 3/3: monotonic_align (the fork StyleTTS2 pins)"
    pip install -q "git+https://github.com/resemble-ai/monotonic_align.git"
fi
python - <<'PY'
import torch, phonemizer, librosa, munch, einops, pandas, monotonic_align
print(f"  torch {torch.__version__}  cuda {torch.version.cuda}  "
      f"avail {torch.cuda.is_available()}  "
      f"{torch.cuda.get_device_name(0) if torch.cuda.is_available() else ''}")
PY

# --- 4. pretrained LibriTTS 2nd-stage checkpoint ---------------------------
if [ ! -f "$WORK/pretrained/Models/LibriTTS/epochs_2nd_00020.pth" ]; then
    echo "== download pretrained LibriTTS"
    python - <<PY
from huggingface_hub import snapshot_download
snapshot_download("yl4579/StyleTTS2-LibriTTS",
                  allow_patterns=["Models/LibriTTS/*"],
                  local_dir="$WORK/pretrained")
PY
fi
ls -la "$WORK/pretrained/Models/LibriTTS/" | tail -2

# --- 5. phonemise the corpus if it has not been ----------------------------
if [ ! -f "$CORPUS/train_list.txt" ]; then
    echo "== phonemise"
    [ -f "$WORK/vb_st2phones.py" ] || {
        echo "!! $WORK/vb_st2phones.py missing -- scp it up"; exit 2; }
    python "$WORK/vb_st2phones.py" --dir "$CORPUS" --val-recordings 12
fi
wc -l "$CORPUS/train_list.txt" "$CORPUS/val_list.txt"

# --- 6. the torch>=2.6 launcher (trap 4) -----------------------------------
cat > "$WORK/st2_train_headless.py" <<'PY'
"""Run StyleTTS2 training with torch.load's pre-2.6 behaviour restored.

StyleTTS2's ASR/JDC/PLBERT checkpoints are full pickles, and torch 2.6 flipped
torch.load's `weights_only` default to True, so every one of them raises
UnpicklingError before a single step runs. Patching here rather than in the
repo means `git pull` cannot silently undo it.
"""
import os, sys, runpy, torch

_orig = torch.load
def _load(*a, **k):
    k.setdefault("weights_only", False)
    return _orig(*a, **k)
torch.load = _load

sys.argv = [sys.argv[1]] + sys.argv[2:]
# ⚠ runpy.run_path does NOT put the script's directory on sys.path the way
# `python foo.py` does, so StyleTTS2's sibling imports (meldataset, models,
# losses, ...) fail with ModuleNotFoundError. Add it explicitly.
sys.path.insert(0, os.path.dirname(os.path.abspath(sys.argv[0])) or ".")
runpy.run_path(sys.argv[0], run_name="__main__")
PY

# --- 7. train, headless ----------------------------------------------------
if [ ! -f "$CONFIG" ]; then
    echo "!! config $CONFIG missing -- scp it up"; exit 2
fi
# ⚠ THE GUARD IS A PIDFILE, NOT pgrep. `pgrep -f train_finetune.py` matches any
# command line that merely CONTAINS the string -- including the ssh wrapper
# shell that launched an earlier attempt, and including this script. That false
# positive silently skipped a launch and left an empty log looking like a hung
# trainer. Check the pid is alive AND that it is python.
PIDFILE="$WORK/train_${VOICE}.pid"
RUNNING=0
if [ -f "$PIDFILE" ]; then
    OLD=$(cat "$PIDFILE" 2>/dev/null || echo "")
    if [ -n "$OLD" ] && kill -0 "$OLD" 2>/dev/null \
       && ps -p "$OLD" -o comm= 2>/dev/null | grep -q python; then
        RUNNING=1
    fi
fi
if [ "$RUNNING" = "1" ]; then
    echo "== training already running (pid $(cat "$PIDFILE"))"
else
    echo "== launching headless -> $LOG"
    cd "$WORK/StyleTTS2"
    # ⚠ StyleTTS2 fragments badly during the joint phase; expandable_segments
    # buys back the ~1.5 GB that sits reserved-but-unallocated. It does NOT
    # substitute for a sane batch_size -- 16 x max_len 400 OOMs an 80 GB A100.
    export PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
    nohup "$VENV/bin/python" "$WORK/st2_train_headless.py" \
        train_finetune.py --config_path "$CONFIG" > "$LOG" 2>&1 &
    echo $! > "$PIDFILE"
    sleep 25
    if ! kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
        echo "!! trainer exited within 25s -- see $LOG"; tail -25 "$LOG"; exit 3
    fi
fi
echo "== last lines of $LOG"
tail -12 "$LOG" 2>/dev/null || true
echo
echo "watch:    ssh ... 'tail -f $LOG'"
echo "fetch:    py vb_st2fetch.py --host <ip> --port <port> --out <dir>"
