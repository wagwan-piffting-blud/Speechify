"""Is the haze the model or the tom8 domain? Held-out Nuance through the simulated channel -> model, next to tom8 ->
model, with a haze number: median spectral flatness of voiced frames, 0.3-3.4 kHz (lower = clearer harmonics).
  python indomain_page.py CHECKPOINT [OUT_NAME]"""
import html
import json
import sys
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
from scipy import signal as sg

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "AP-BWE"))
from datasets.dataset import amp_pha_istft, amp_pha_stft  # noqa: E402
from env import AttrDict  # noqa: E402
from models.model import APNet_BWE_Model  # noqa: E402

from degrade import degrade  # noqa: E402
from demo_page import PAGE, RECS, TOM8, riff, ASR  # noqa: E402

from tb_paths import LISTEN, WORK  # noqa: E402


def flatness(y, sr=16000, lo=300, hi=3400):
    f, _, S = sg.stft(y, sr, nperseg=512, noverlap=384)
    P = np.abs(S) ** 2 + 1e-14
    band = (f >= lo) & (f <= hi)
    e = P.sum(0)
    voiced = (e > np.percentile(e, 50)) & (P[(f > 80) & (f < 1000)].sum(0) > 0.5 * e)
    Pb = P[band][:, voiced]
    return float(np.median(np.exp(np.log(Pb).mean(0)) / Pb.mean(0)))


def run(model, h, x, dev):
    with torch.no_grad():
        xi = torch.tensor(x, dtype=torch.float32, device=dev)[None]
        m, p, _ = amp_pha_stft(xi, h.n_fft, h.hop_size, h.win_size)
        mg, pg, _ = model(m, p)
        y = amp_pha_istft(mg, pg, h.n_fft, h.hop_size, h.win_size)[0].cpu().numpy()
    return np.pad(y, (0, max(0, len(x) - len(y))))[:len(x)]


def main():
    ck = Path(sys.argv[1])
    steps = int(ck.name.split("_")[-1])
    name = sys.argv[2] if len(sys.argv) > 2 else f"tom_bwe_indomain_{steps // 1000}k"
    out = LISTEN / name
    out.mkdir(parents=True, exist_ok=True)
    h = AttrDict(json.loads((ck.parent / "config.json").read_text()))
    dev = "cuda"
    model = APNet_BWE_Model(h).to(dev)
    model.load_state_dict(torch.load(ck, map_location=dev, weights_only=False)["generator"])
    model.eval()
    d = WORK / "tombwe" / "data"
    hr = np.memmap(d / "hr16.f32", np.float32, "r")
    sp = json.load(open(d / "spans.json"))
    fir = np.load(d / "eq_fir.npy")
    gain = json.load(open(d / "level.json"))["gain"]
    cells, fl = [], {k: [] for k in ("Nuance clean", "Nuance via channel", "model(Nuance via channel)", "tom8",
                                     "model(tom8)")}
    for k, bi in enumerate((3, 30, 60, 90, 120)):
        a, b = sp["val"][bi]
        x = np.asarray(hr[a:a + 16000 * 6], np.float64) * gain
        lr = degrade(x, fir, 1.0, 16000)
        arms = {"Nuance clean": x, "Nuance via channel": lr, "model(Nuance via channel)": run(model, h, lr, dev)}
        players = []
        for lab, y in arms.items():
            fl[lab].append(flatness(y))
            fn = f"v{k}_{lab.replace(' ', '_').replace('(', '').replace(')', '')}.wav"
            sf.write(out / fn, np.clip(y, -1, 1), 16000, subtype="PCM_16")
            players.append(f'<figure><figcaption>{html.escape(lab)}</figcaption><audio controls preload="none" '
                           f'src="{fn}?v={steps}"></audio></figure>')
        cells.append(f'<section><p class="src">held-out Nuance block {bi} &middot; haze '
                     f'{" / ".join(f"{fl[l][-1]:.3f}" for l in arms)}</p><div class="row">{"".join(players)}</div>'
                     f'</section>')
    ents, xa = riff(ASR)
    t8 = np.load(TOM8, mmap_mode="r")
    starts = {nm: o for o, nm in ents}
    ends = dict(zip([nm for _, nm in ents], [o for o, _ in ents[1:]] + [len(xa)]))
    for want in RECS:
        nm = next(n for n in starts if want.lower() in n.lower())
        s, e = starts[nm], ends[nm]
        up = sg.resample_poly(np.asarray(t8[s // 2:e // 2], np.float64) / 32768, 2, 1)[:e - s]
        fl["tom8"].append(flatness(up))
        fl["model(tom8)"].append(flatness(run(model, h, up, dev)))
    summary = "  ".join(f"{k}: {np.median(v):.3f}" for k, v in fl.items())
    print("haze (median voiced spectral flatness, 0.3-3.4 kHz):", summary)
    hb = {"Nuance clean": [], "model(Nuance via channel)": [], "model(tom8)": [], "AudioSR": []}
    for bi in (3, 30, 60, 90, 120):
        a, b = sp["val"][bi]
        x = np.asarray(hr[a:a + 16000 * 6], np.float64) * gain
        hb["Nuance clean"].append(flatness(x, lo=4200, hi=7000))
        hb["model(Nuance via channel)"].append(flatness(run(model, h, degrade(x, fir, 1.0, 16000), dev),
                                                        lo=4200, hi=7000))
    for want in RECS:
        nm = next(n for n in starts if want.lower() in n.lower())
        s, e = starts[nm], ends[nm]
        up = sg.resample_poly(np.asarray(t8[s // 2:e // 2], np.float64) / 32768, 2, 1)[:e - s]
        hb["model(tom8)"].append(flatness(run(model, h, up, dev), lo=4200, hi=7000))
        hb["AudioSR"].append(flatness(xa[s:e] / 32768, lo=4200, hi=7000))
    print("high band (voiced flatness, 4.2-7 kHz; 1.0 = white noise):",
          "  ".join(f"{k}: {np.median(v):.3f}" for k, v in hb.items()))
    note = (f"Held-out Nuance Tom (never trained on) &rarr; simulated tom8 channel &rarr; model at {steps:,} steps. "
            f"If the model's output here is clean, the haze on tom8 is a channel mismatch, not the model. "
            f"Haze numbers per row = spectral flatness of voiced frames (lower = clearer). Medians: {summary}")
    (out / "index.html").write_text(PAGE.format(title="Tom BWE in-domain check", note=note, cells="".join(cells)),
                                    encoding="utf-8")
    print(f"http://192.168.1.3:8796/{name}/")


if __name__ == "__main__":
    main()
