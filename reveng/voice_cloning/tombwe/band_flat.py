"""Voiced spectral flatness per band: clean Nuance target vs model output (held-out), to pick an SBR source band.
  python band_flat.py CHECKPOINT"""
import json
import sys
from pathlib import Path

import numpy as np
import torch

from degrade import degrade
from indomain_page import WORK, APNet_BWE_Model, AttrDict, flatness, run

ck = Path(sys.argv[1])
h = AttrDict(json.loads((ck.parent / "config.json").read_text()))
model = APNet_BWE_Model(h).to("cuda")
model.load_state_dict(torch.load(ck, map_location="cuda", weights_only=False)["generator"])
model.eval()
d = WORK / "tombwe" / "data"
hr = np.memmap(d / "hr16.f32", np.float32, "r")
sp = json.load(open(d / "spans.json"))
fir = np.load(d / "eq_fir.npy")
gain = json.load(open(d / "level.json"))["gain"]
bands = [(300, 1000), (1000, 2000), (2000, 3000), (3000, 4000), (4200, 5500), (5500, 7000)]
res = {"target": {b: [] for b in bands}, "model": {b: [] for b in bands}}
for bi in (3, 30, 60, 90, 120, 140):
    a, _ = sp["val"][bi]
    x = np.asarray(hr[a:a + 16000 * 6], np.float64) * gain
    y = run(model, h, degrade(x, fir, 1.0, 16000), "cuda")
    for b in bands:
        res["target"][b].append(flatness(x, lo=b[0], hi=b[1]))
        res["model"][b].append(flatness(y, lo=b[0], hi=b[1]))
for k, v in res.items():
    print(f"{k:7s} " + "  ".join(f"{a}-{b}: {np.median(v[(a, b)]):.3f}" for a, b in bands))
