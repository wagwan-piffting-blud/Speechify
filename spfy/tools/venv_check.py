"""Import check for the Speechify tooling venv (make_venv.sh): every core module imports, and torch sees the GPU."""
import importlib
import sys

CORE = ["numpy", "scipy", "soundfile", "tqdm", "parselmouth", "pyworld", "matplotlib", "sklearn", "librosa", "numba",
        "pefile", "capstone", "audioop", "psutil", "yaml", "flask", "faster_whisper", "nltk", "wordfreq", "pypdf",
        "phonemizer", "frida", "torch", "torchaudio", "torchcrepe"]


def main():
    bad = []
    for m in CORE:
        try:
            importlib.import_module(m)
        except Exception as e:
            bad.append(f"{m}: {e}")
    import torch
    gpu = torch.cuda.get_device_name(0) if torch.cuda.is_available() else "NO GPU"
    print(f"python {sys.version.split()[0]} at {sys.executable}")
    print(f"torch {torch.__version__}, CUDA available: {torch.cuda.is_available()} ({gpu})")
    print(f"{len(CORE) - len(bad)}/{len(CORE)} core modules import")
    for b in bad:
        print("  FAIL " + b)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
