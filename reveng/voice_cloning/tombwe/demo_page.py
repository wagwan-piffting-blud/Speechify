"""Ear page: 10 tom8 recordings x {tom8, AudioSR, H8 (deployed), Tom-BWE top band only, Tom-BWE full}.
top = LP(tom8 x2) + HP(model) with a 511-tap complementary split at 3.6 kHz; full = the model's whole output.
  python demo_page.py CHECKPOINT [OUT_NAME=tom_bwe_<steps>]"""
import html
import json
import struct
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import soundfile as sf  # noqa: E402
import torch  # noqa: E402
from scipy import signal as sg  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent / "AP-BWE"))
from datasets.dataset import amp_pha_istft, amp_pha_stft  # noqa: E402
from env import AttrDict  # noqa: E402
from models.model import APNet_BWE_Model  # noqa: E402

from sbr import with_sbr  # noqa: E402

from tb_paths import ASR, LISTEN, REPO, TOM8, WORK  # noqa: E402

H8 = str(REPO / "en-US" / "tom" / "tom16.vdb")
RECS = ["news7_030", "news5_038", "news09_060", "news09_021", "news10_053", "news6_018", "news10_091",
        "usCity_022", "news19_061", "letter_088"]
XO = 3600

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
:root {{ --bg: #f6f5f1; --fg: #1d1c1a; --mute: #6b675f; --line: #dcd8cf; --card: #fffdf8; }}
@media (prefers-color-scheme: dark) {{ :root {{ --bg: #161513; --fg: #ebe7df; --mute: #a19b90; --line: #34312c;
    --card: #1f1d1a; color-scheme: dark; }} }}
body {{ background: var(--bg); color: var(--fg); font: 15px/1.45 system-ui, sans-serif; margin: 0;
    padding: 12px 16px 40px; }}
h1 {{ font-size: 18px; margin: 4px 0 2px; }}
.note {{ color: var(--mute); font-size: 13px; margin: 0 0 14px; max-width: 80ch; }}
section {{ background: var(--card); border: 1px solid var(--line); border-radius: 8px; padding: 10px 12px;
    margin-bottom: 12px; }}
.src {{ margin: 0 0 8px; color: var(--mute); font-size: 12px; }}
.row {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 8px; }}
figure {{ margin: 0; min-width: 0; }}
figcaption {{ font-size: 13px; font-weight: 600; margin-bottom: 2px; }}
audio {{ width: 100%; }}
img {{ max-width: 100%; margin-top: 8px; border-radius: 4px; }}
</style></head><body>
<h1>{title}</h1>
<p class="note">{note}</p>
{cells}
</body></html>
"""


def riff(path):
    buf = (np.frombuffer(Path(path).read_bytes(), dtype=np.uint8) ^ np.uint8(0xCE)).tobytes()
    out, p, end = {}, 12, 8 + struct.unpack_from("<I", buf, 4)[0]
    while p + 8 <= end:
        fcc, size = buf[p:p + 4], struct.unpack_from("<I", buf, p + 4)[0]
        out[fcc] = (p + 8, size)
        p += 8 + size + (size & 1)
    ip = out[b"indx"][0]
    n = struct.unpack_from("<I", buf, ip)[0]
    ip += 4
    ents = []
    for _ in range(n):
        o = struct.unpack_from("<I", buf, ip)[0]
        nl = struct.unpack_from("<H", buf, ip + 4)[0]
        ents.append((o // 2, buf[ip + 6:ip + 6 + nl].decode("latin-1")))
        ip += 6 + nl
    d0, dn = out[b"data"]
    return ents, np.frombuffer(buf, dtype="<i2", count=dn // 2, offset=d0)


def split_filters():
    lp = sg.firwin(511, XO, fs=16000)
    hp = -lp
    hp[255] += 1
    return lp, hp


def indomain_rows(model, h, dev, out, steps):
    """Held-out Nuance Tom: clean | through the simulated tom8 channel | model | model + SBR."""
    from degrade import degrade
    work = WORK / "tombwe" / "data"
    hr = np.memmap(work / "hr16.f32", np.float32, "r")
    sp = json.load(open(work / "spans.json"))
    fir = np.load(work / "eq_fir.npy")
    gain = json.load(open(work / "level.json"))["gain"]
    secs = []
    for k, bi in enumerate((3, 60, 120)):
        a, _ = sp["val"][bi]
        x = np.asarray(hr[a:a + 16000 * 6], np.float64) * gain
        lr = degrade(x, fir, 1.0, 16000)
        with torch.no_grad():
            m, p, _ = amp_pha_stft(torch.tensor(lr, dtype=torch.float32, device=dev)[None], h.n_fft, h.hop_size,
                                   h.win_size)
            mg, pg, _ = model(m, p)
            y = amp_pha_istft(mg, pg, h.n_fft, h.hop_size, h.win_size)[0].cpu().numpy()
        y = np.pad(y, (0, max(0, len(x) - len(y))))[:len(x)]
        players = []
        for lab, z in (("Nuance clean", x), ("via tom8 channel", lr), ("model", y), ("model + SBR", with_sbr(y))):
            fn = f"n{k}_{lab.replace(' ', '_').replace('+', 'p')}.wav"
            sf.write(out / fn, np.clip(z, -1, 1), 16000, subtype="PCM_16")
            players.append(f'<figure><figcaption>{html.escape(lab)}</figcaption><audio controls preload="none" '
                           f'src="{fn}?v={steps}"></audio></figure>')
        secs.append(f'<section><p class="src">held-out Nuance Tom (not trained on), block {bi}: the same check '
                    f'with a clean original to compare against</p><div class="row">{"".join(players)}</div></section>')
    return "".join(secs)


def main():
    ck = Path(sys.argv[1])
    steps = int(ck.name.split("_")[-1])
    name = sys.argv[2] if len(sys.argv) > 2 else f"tom_bwe_{steps // 1000}k"
    out = LISTEN / name
    out.mkdir(parents=True, exist_ok=True)
    h = AttrDict(json.loads((ck.parent / "config.json").read_text()))
    dev = "cuda"
    model = APNet_BWE_Model(h).to(dev)
    model.load_state_dict(torch.load(ck, map_location=dev)["generator"])
    model.eval()
    ents, xa = riff(ASR)
    _, xh = riff(H8)
    t8 = np.load(TOM8, mmap_mode="r")
    starts = {nm: o for o, nm in ents}
    ends = dict(zip([nm for _, nm in ents], [o for o, _ in ents[1:]] + [len(xa)]))
    lp, hp = split_filters()
    cells = []
    for k, want in enumerate(RECS):
        nm = next((n for n in starts if want.lower() in n.lower()), None)
        if nm is None:
            print("missing", want)
            continue
        s, e = starts[nm], ends[nm]
        x8 = np.asarray(t8[s // 2:e // 2], np.float64) / 32768
        up = sg.resample_poly(x8, 2, 1)[:e - s]
        with torch.no_grad():
            xi = torch.tensor(up, dtype=torch.float32, device=dev)[None]
            m, p, _ = amp_pha_stft(xi, h.n_fft, h.hop_size, h.win_size)
            mg, pg, _ = model(m, p)
            full = amp_pha_istft(mg, pg, h.n_fft, h.hop_size, h.win_size)[0].cpu().numpy()[:len(up)]
        full = np.pad(full, (0, len(up) - len(full)))
        top = sg.fftconvolve(up, lp, "same") + sg.fftconvolve(full, hp, "same")
        arms = {"tom8": up, "AudioSR": xa[s:e] / 32768, "H8 (deployed)": xh[s:e] / 32768,
                "Tom-BWE top only": top, "Tom-BWE full": full,
                "SBR top only": with_sbr(full, low=up), "SBR full": with_sbr(full)}
        players = []
        fig, axs = plt.subplots(1, len(arms), figsize=(3.2 * len(arms), 2.4), sharey=True)
        for (lab, y), ax in zip(arms.items(), axs):
            fn = f"r{k:02d}_{lab.split()[0].replace('(', '')}_{lab.split()[-1]}.wav".replace("/", "")
            sf.write(out / fn, np.clip(y, -1, 1), 16000, subtype="PCM_16")
            players.append(f'<figure><figcaption>{html.escape(lab)}</figcaption><audio controls preload="none" '
                           f'src="{fn}?v={steps}"></audio></figure>')
            f, t, S = sg.spectrogram(y, 16000, nperseg=512, noverlap=384)
            ax.pcolormesh(t, f / 1000, 10 * np.log10(S + 1e-12), vmin=-120, vmax=-30, shading="auto",
                          cmap="magma")
            ax.set_title(lab, fontsize=9)
            ax.tick_params(labelsize=7)
        axs[0].set_ylabel("kHz", fontsize=8)
        fig.tight_layout()
        fig.savefig(out / f"r{k:02d}.png", dpi=80)
        plt.close(fig)
        cells.append(f'<section><p class="src">{html.escape(nm)} &middot; {(e - s) / 16000:.1f} s</p>'
                     f'<div class="row">{"".join(players)}</div><img src="r{k:02d}.png?v={steps}" alt="spectrograms">'
                     f'</section>')
        print(f"{nm}: {(e - s) / 16000:.1f} s")
    cells.append(indomain_rows(model, h, dev, out, steps))
    note = (f"Tom-BWE = an 8&rarr;16 kHz model (AP-BWE) trained on 8.4 h of Nuance Vocalizer Tom put through the "
            f"tom8 channel (tom8 EQ, 8 kHz, G.711 &micro;-law), checkpoint {steps:,} steps. <b>top only</b> keeps "
            f"tom8 below {XO / 1000:.1f} kHz and adds the model's band above (timing and joins untouched). "
            f"<b>full</b> is the model's whole output (also re-voices the low band toward Nuance Tom's EQ). "
            f"tom8 = the original 8 kHz recording; AudioSR = the old tom16.vdb; H8 = the deployed tom16.vdb. "
            f"<b>SBR</b> arms replace the model's noise-like 4&ndash;8 kHz band with its own 1&ndash;3 kHz band "
            f"shifted up (Tom's real harmonics) and re-shaped to the model's envelope. The last three rows are "
            f"held-out Nuance Tom, so you can hear the model against a clean original.")
    (out / "index.html").write_text(PAGE.format(title="Tom bandwidth extension", note=note, cells="".join(cells)),
                                    encoding="utf-8")
    print(f"http://192.168.1.3:8796/{name}/")


if __name__ == "__main__":
    main()
