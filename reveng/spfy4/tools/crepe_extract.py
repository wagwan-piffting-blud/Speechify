#!/usr/bin/env python3
"""CREPE F0 extractor — run with the ASR venv (torch + torchcrepe), since
pyworld can't track the v4 recordings. wav -> npy of shape (2, frames) =
[f0_hz; periodicity] at a 10 ms hop.

    /home/wags/.venvs/speechify/bin/python crepe_extract.py <in.wav> <out.npy>
"""
import sys

import numpy as np
import soundfile as sf
import torch
import torchcrepe


def main():
    x, sr = sf.read(sys.argv[1])
    if x.ndim > 1:
        x = x.mean(1)
    xt = torch.tensor(x, dtype=torch.float32)[None]
    hop = int(sr * 0.01)
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    f0, pd = torchcrepe.predict(xt, sr, hop_length=hop, fmin=70, fmax=300,
                                model="full", return_periodicity=True,
                                batch_size=2048, device=dev)
    np.save(sys.argv[2], np.stack([f0[0].cpu().numpy(), pd[0].cpu().numpy()]))


if __name__ == "__main__":
    main()
