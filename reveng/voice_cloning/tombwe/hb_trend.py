"""High-band harmonicity per checkpoint: median voiced spectral flatness 4.2-7 kHz on held-out Nuance via the channel
and on tom8 (targets: Nuance clean 0.271; AudioSR 0.184; white noise 1.0).
  python hb_trend.py CKPT_DIR"""
import json
import sys
from pathlib import Path

import numpy as np
import torch
from scipy import signal as sg

from degrade import degrade
from demo_page import ASR, RECS, TOM8, riff
from indomain_page import WORK, APNet_BWE_Model, AttrDict, flatness, run


def main():
    cdir = Path(sys.argv[1])
    h = AttrDict(json.loads((cdir / "config.json").read_text()))
    dev = "cuda"
    d = WORK / "tombwe" / "data"
    hr = np.memmap(d / "hr16.f32", np.float32, "r")
    sp = json.load(open(d / "spans.json"))
    fir = np.load(d / "eq_fir.npy")
    gain = json.load(open(d / "level.json"))["gain"]
    val = []
    for bi in (3, 30, 60, 90, 120, 140):
        a, _ = sp["val"][bi]
        x = np.asarray(hr[a:a + 16000 * 6], np.float64) * gain
        val.append(degrade(x, fir, 1.0, 16000))
    ents, xa = riff(ASR)
    t8 = np.load(TOM8, mmap_mode="r")
    starts = {nm: o for o, nm in ents}
    ends = dict(zip([nm for _, nm in ents], [o for o, _ in ents[1:]] + [len(xa)]))
    tom = []
    for want in RECS:
        nm = next(n for n in starts if want.lower() in n.lower())
        s, e = starts[nm], ends[nm]
        tom.append(sg.resample_poly(np.asarray(t8[s // 2:e // 2], np.float64) / 32768, 2, 1)[:e - s])
    for ck in sorted(cdir.glob("g_*")):
        model = APNet_BWE_Model(h).to(dev)
        model.load_state_dict(torch.load(ck, map_location=dev, weights_only=False)["generator"])
        model.eval()
        fv = np.median([flatness(run(model, h, x, dev), lo=4200, hi=7000) for x in val])
        ft = np.median([flatness(run(model, h, x, dev), lo=4200, hi=7000) for x in tom])
        print(f"{ck.name}: high-band flatness  held-out Nuance {fv:.3f}   tom8 {ft:.3f}", flush=True)


if __name__ == "__main__":
    main()
