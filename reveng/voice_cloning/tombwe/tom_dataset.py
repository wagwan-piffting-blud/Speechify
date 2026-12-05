"""AP-BWE dataset for Tom: target = Nuance Tom at 16 kHz (hiss-gated), input = the same audio through the tom8 channel
(degrade.py). Both carry the same random level, so the model is level-preserving."""
import json
import random
from pathlib import Path

import numpy as np
import torch

from degrade import degrade

MARGIN = 1024


class TomDataset(torch.utils.data.Dataset):
    def __init__(self, data_dir, split, segment_size, n_items, seed=None):
        d = Path(data_dir)
        self.path = d / "hr16.f32"
        sp = json.load(open(d / "spans.json"))
        self.blocks = sp[split]
        self.n = sp["n"]
        self.fir = np.load(d / "eq_fir.npy")
        self.gain = json.load(open(d / "level.json"))["gain"]
        self.seg = segment_size
        self.n_items = n_items
        self.fixed = seed is not None
        self.rng = random.Random(seed)
        self.fixed_starts = None
        lens = np.array([b - a for a, b in self.blocks], float)
        self.w = lens / lens.sum()
        self.hr = None
        if self.fixed:
            r = np.random.default_rng(seed)
            idx = r.choice(len(self.blocks), n_items, replace=len(self.blocks) < n_items)
            self.fixed_starts = [self.blocks[i][0] + int(r.integers(0, max(1, self.blocks[i][1] - self.blocks[i][0]
                                                                        - segment_size))) for i in idx]

    def _open(self):
        if self.hr is None:
            self.hr = np.memmap(self.path, np.float32, "r", shape=(self.n,))

    def _pick(self, rng):
        for _ in range(8):
            a, b = self.blocks[rng.choices(range(len(self.blocks)), weights=self.w)[0]]
            s = rng.randint(a, max(a, b - self.seg))
            x = self.hr[s:s + self.seg]
            if np.sqrt(np.mean(np.square(x))) > 0.003 or rng.random() < 0.1:
                return s
        return s

    def __getitem__(self, i):
        self._open()
        if self.fixed:
            s, g = self.fixed_starts[i], self.gain
        else:
            rng = random
            s = self._pick(rng)
            g = self.gain * 10 ** (rng.uniform(-4, 4) / 20)
        lo, hi = max(0, s - MARGIN), min(self.n, s + self.seg + MARGIN)
        x = np.asarray(self.hr[lo:hi], np.float64)
        lr = degrade(x, self.fir, g, 16000)
        k = s - lo
        hr = (x * g)[k:k + self.seg]
        lr = lr[k:k + self.seg]
        if len(hr) < self.seg:
            hr = np.pad(hr, (0, self.seg - len(hr)))
            lr = np.pad(lr, (0, self.seg - len(lr)))
        return torch.tensor(hr, dtype=torch.float32), torch.tensor(lr, dtype=torch.float32)

    def __len__(self):
        return self.n_items
