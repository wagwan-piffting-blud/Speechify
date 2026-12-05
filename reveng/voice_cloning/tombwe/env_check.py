import importlib

for m in ("torch", "torchaudio", "einops", "natsort", "tensorboard", "matplotlib", "scipy", "soundfile"):
    try:
        mod = importlib.import_module(m)
        print(f"{m:12s} {getattr(mod, '__version__', '?')}")
    except Exception as e:
        print(f"{m:12s} MISSING ({e.__class__.__name__}: {e})")
import torch

print("cuda", torch.cuda.is_available(), torch.version.cuda, torch.cuda.get_device_name(0) if torch.cuda.is_available() else "")
