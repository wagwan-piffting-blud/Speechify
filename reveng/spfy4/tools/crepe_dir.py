#!/usr/bin/env python3
"""
Batch CREPE over a directory: every *.wav gets a sibling <name>.crepe.npy of
shape (2, frames) = [f0_hz; periodicity] at a 10 ms hop. GPU venv:

    /home/wags/.venvs/speechify/bin/python crepe_dir.py <dir> [<dir>...]

Skips wavs whose npy already exists (restartable).
"""
import sys
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
import torchcrepe
from tqdm import tqdm

FMIN, FMAX = 70.0, 340.0


def main():
    wavs = []
    for d in sys.argv[1:]:
        wavs.extend(sorted(Path(d).glob("*.wav")))
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    todo = [w for w in wavs
            if not Path(str(w.with_suffix("")) + ".crepe.npy").exists()]
    print(f"CREPE ({dev}) over {len(todo)} wavs ({len(wavs) - len(todo)} cached)")
    for w in tqdm(todo):
        x, sr = sf.read(str(w), dtype="float32")
        if x.ndim > 1:
            x = x.mean(1)
        xt = torch.tensor(x, dtype=torch.float32)[None]
        f0, pd = torchcrepe.predict(
            xt, sr, hop_length=int(sr * 0.01), fmin=FMIN, fmax=FMAX,
            model="full", return_periodicity=True, batch_size=2048,
            device=dev)
        np.save(str(w.with_suffix("")) + ".crepe.npy",
                np.stack([f0[0].cpu().numpy(), pd[0].cpu().numpy()]))


if __name__ == "__main__":
    main()
