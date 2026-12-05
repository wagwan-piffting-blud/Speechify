"""BWE training data from a Nuance VE voicebank (v2 extraction, VocalizerVE/voicebank/ve_extract2), for the teacher
voice in BWE_VOICE (tom or ava; see tb_paths.py). ref8 is the teacher's 8 kHz channel reference (tom8, or jill8 for
Ava; `python tb_paths.py ref8` writes it).

  python prep.py targets   decode chains, hiss-gate > 4 kHz with the decoder's own noise level, 22.05 -> 16 kHz
                           -> data/hr16.f32 + data/spans.json (train / val 10 s blocks, never across chains)
  python prep.py eq        LTAS(ref8) / LTAS(teacher degraded without EQ) -> data/eq_fir.npy + data/level.json
  python prep.py check     30 s of degraded input + target WAVs, and LTAS after EQ vs ref8
"""
import csv
import json
import sys

import numpy as np
import soundfile as sf
import torch
import torchaudio.functional as aF
from scipy import signal as sg

from tb_paths import REF8, TEACHER, VOICE, VOICEBANK, WORK  # noqa: E402

sys.path.insert(0, str(VOICEBANK))
from ve_extract_v2 import F, IDX, NS, STEP, decode, depage  # noqa: E402

from degrade import degrade, ltas  # noqa: E402

TOM8 = REF8
V2 = WORK / f"ve_{VOICE}_v2c"
OUT = WORK / "tombwe" / "data"
SR_IN, SR = 22050, 16000
NFFT, HOP = 512, 128
GMIN = 10 ** (-10 / 20)
BLOCK_S, VAL_EVERY = 10.0, 20
MAX_FRAMES = 600000
dev = "cuda"


def frame_noise(buf, offs):
    """Mean ADPCM quantisation noise variance (PCM units^2) per 128-sample frame: uniform error over step/8."""
    fr = buf[offs[:, None] + np.arange(F)]
    si = fr[:, 0].astype(np.int32)
    acc = np.zeros(len(offs))
    for n in range(NS):
        g, j = divmod(n, 8)
        b = fr[:, 4 + 5 * g + j // 2].astype(np.int32)
        nib = (b >> 4) & 15 if j % 2 == 0 else b & 15
        acc += (STEP[si] / 8 * 4) ** 2 / 12
        si = np.clip(si + IDX[nib], 0, 88)
    return acc / NS


def hiss_gate(x, nvar):
    """Wiener gain above 4 kHz against white noise of known per-ADPCM-frame variance; floor -10 dB."""
    xt = torch.tensor(x, device=dev)
    w = torch.hann_window(NFFT, device=dev)
    X = torch.stft(xt, NFFT, HOP, window=w, return_complex=True)
    T = X.shape[1]
    nv = torch.tensor(np.pad(nvar, (2, 2), mode="edge"), device=dev, dtype=torch.float32)
    idx = torch.arange(T, device=dev)
    nf = torch.stack([nv[(idx + k).clamp(max=len(nv) - 1)] for k in range(4)]).mean(0) * (w ** 2).sum()
    P = X.abs() ** 2
    g = (1 - nf[None] / P.clamp_min(1e-9)).clamp(min=GMIN ** 2).sqrt()
    g = torch.nn.functional.avg_pool2d(g[None, None], (3, 3), 1, 1, count_include_pad=False)[0, 0]
    f = torch.fft.rfftfreq(NFFT, 1 / SR_IN).to(dev)
    ramp = ((f - 3500) / 1000).clamp(0, 1)[:, None]
    X = X * (1 - ramp + ramp * g)
    y = torch.istft(X, NFFT, HOP, window=w, length=len(x))
    return y


def targets():
    OUT.mkdir(parents=True, exist_ok=True)
    buf, _ = depage(np.fromfile(TEACHER["dat"], np.uint8), TEACHER["tail"])
    st = np.memmap(V2 / "stream.raw", np.int16, "r")
    rows = list(csv.DictReader(open(V2 / "chains.csv")))
    # Ava's recordings are one 9.3 h chain: worked in pieces of at most MAX_FRAMES (Tom's longest chain is shorter,
    # so his pieces are his chains). A piece is its own span; training blocks never cross one.
    pieces = []
    for r in rows:
        n, o, s0 = int(r["n_frames"]), int(r["depaged_offset"]), int(r["first_sample"])
        for k in range(0, n, MAX_FRAMES):
            pieces.append((o + k * F, s0 + k * NS, min(MAX_FRAMES, n - k)))
    n16 = sum(int(np.ceil(n * NS * SR / SR_IN)) for _, _, n in pieces)
    hr = np.memmap(OUT / "hr16.f32", np.float32, "w+", shape=(n16,))
    spans, pos, red = [], 0, []
    for o, s0, n in pieces:
        x = np.asarray(st[s0:s0 + n * NS], np.float32)
        nvar = frame_noise(buf, o + F * np.arange(n))
        y = hiss_gate(x, nvar)
        red.append(float(10 * torch.log10((y ** 2).mean() / (torch.tensor(x, device=dev) ** 2).mean())))
        y16 = aF.resample(y[None], SR_IN, SR, lowpass_filter_width=64, rolloff=0.985,
                          resampling_method="sinc_interp_kaiser", beta=14.77)[0]
        y16 = (y16 / 32768).cpu().numpy()
        hr[pos:pos + len(y16)] = y16
        spans.append([pos, pos + len(y16)])
        pos += len(y16)
    hr.flush()
    train, val, k = [], [], 0
    blk = int(BLOCK_S * SR)
    for a, b in spans:
        for s in range(a, b - SR, blk):
            (val if k % VAL_EVERY == VAL_EVERY - 1 else train).append([s, min(s + blk, b)])
            k += 1
    json.dump({"n": pos, "chains": spans, "src": [s0 for _, s0, _ in pieces], "train": train, "val": val},
              open(OUT / "spans.json", "w"))
    print(f"hr16: {pos / SR / 3600:.3f} h, {len(train)} train / {len(val)} val blocks; "
          f"hiss gate changed total power by {np.median(red):+.2f} dB (median over chains)")


def eq():
    hr = np.memmap(OUT / "hr16.f32", np.float32, "r")
    sp = json.load(open(OUT / "spans.json"))
    rng = np.random.default_rng(0)
    picks = rng.choice(len(sp["train"]), 360, replace=False)
    nu = np.concatenate([np.asarray(hr[sp["train"][i][0]:sp["train"][i][1]]) for i in picks])
    t8 = np.load(TOM8, mmap_mode="r")
    print(f"{TOM8.stem}: {len(t8):,} samples = {len(t8) / 8000 / 3600:.2f} h at 8 kHz, peak {np.abs(t8[:8000 * 600]).max():.3f}")
    t8s = np.asarray(t8[::1], np.float64)
    if np.abs(t8s).max() > 2:
        t8s = t8s / 32768
    f, Lt, rt = ltas(t8s, 8000)
    _, Ln, rn = ltas(degrade(nu, None, 1.0, 8000), 8000)
    g0 = rt / rn
    _, Ln, rn = ltas(degrade(nu, None, g0, 8000), 8000)
    ratio = 10 * np.log10(Lt / Ln)
    ratio -= ratio[(f >= 500) & (f < 1000)].mean()
    oct6 = np.array([ratio[(f >= max(fc / 2 ** (1 / 6), 60)) & (f <= fc * 2 ** (1 / 6))].mean() for fc in f[1:]])
    oct6 = np.where(np.isnan(oct6), oct6[~np.isnan(oct6)][0], oct6)
    sm = np.concatenate([[oct6[0]], oct6]).clip(-12, 12)
    fe = np.concatenate([f, [8000]])
    ge = np.concatenate([10 ** (sm / 20), [10 ** (sm[-1] / 20)]])
    fir = sg.firwin2(1023, fe, ge, fs=SR)
    np.save(OUT / "eq_fir.npy", fir)
    _, Ln2, rn2 = ltas(degrade(nu, fir, 1.0, 8000), 8000)
    gain = rt / rn2
    json.dump({"gain": float(gain), "tom8_speech_rms": float(rt)}, open(OUT / "level.json", "w"))
    print(f"level gain into the mu-law stage: {20 * np.log10(gain):+.1f} dB")
    print(f"EQ ({TOM8.stem} / {VOICE}-through-chain), dB at 250 Hz steps:")
    print("  " + " ".join(f"{fc:.0f}:{sm[np.argmin(abs(f - fc))]:+.1f}" for fc in range(250, 4000, 250)))


def check():
    hr = np.memmap(OUT / "hr16.f32", np.float32, "r")
    sp = json.load(open(OUT / "spans.json"))
    fir = np.load(OUT / "eq_fir.npy")
    gain = json.load(open(OUT / "level.json"))["gain"]
    a, b = sp["val"][3]
    x = np.asarray(hr[a:b], np.float64)
    lr16 = degrade(x, fir, gain, SR)
    sf.write(OUT / "check_target16.wav", x, SR, subtype="PCM_16")
    sf.write(OUT / "check_input16.wav", lr16 / gain, SR, subtype="PCM_16")
    t8 = np.load(TOM8, mmap_mode="r")
    t8s = np.asarray(t8, np.float64)
    if np.abs(t8s).max() > 2:
        t8s = t8s / 32768
    f, Lt, _ = ltas(t8s, 8000)
    picks = np.random.default_rng(1).choice(len(sp["train"]), 200, replace=False)
    nu = np.concatenate([np.asarray(hr[sp["train"][i][0]:sp["train"][i][1]]) for i in picks])
    _, Ln, _ = ltas(degrade(nu, fir, gain, 8000), 8000)
    d = 10 * np.log10(Lt / Ln)
    d -= d[(f >= 500) & (f < 1000)].mean()
    print(f"after EQ, {TOM8.stem} minus degraded {VOICE} (dB), 250 Hz steps:")
    print("  " + " ".join(f"{fc}:{d[np.argmin(abs(f - fc))]:+.1f}" for fc in range(250, 4000, 250)))
    raw = np.memmap(V2 / "stream.raw", np.int16, "r")
    rows = list(csv.DictReader(open(V2 / "chains.csv")))
    ci = 95 if VOICE == "tom" else 2
    s0 = (sp["src"][ci] if "src" in sp else int(rows[ci]["first_sample"])) + SR_IN * 600
    xr = aF.resample(torch.tensor(np.asarray(raw[s0:s0 + SR_IN * 120], np.float32) / 32768)[None], SR_IN, SR)[0].numpy()
    c0 = sp["chains"][ci][0] + SR * 600
    xg = np.asarray(hr[c0:c0 + len(xr)], np.float64)
    for name, z in (("ungated", xr), ("gated", xg)):
        ff, _, S = sg.stft(z, SR, nperseg=512)
        P = np.abs(S) ** 2
        voiced = P[(ff > 100) & (ff < 1000)].sum(0) > 0.6 * P.sum(0)
        print(f"  {name:8s} voiced-frame 4-8 kHz level re 0.5-1 kHz: "
              f"{10 * np.log10(P[ff >= 4000][:, voiced].mean() / P[(ff >= 500) & (ff < 1000)][:, voiced].mean()):+.1f} dB")
    print(f"wrote {OUT / 'check_input16.wav'} and {OUT / 'check_target16.wav'}")


if __name__ == "__main__":
    {"targets": targets, "eq": eq, "check": check}[sys.argv[1]]()
