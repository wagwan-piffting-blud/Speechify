#!/usr/bin/env python3
"""Render text through a fine-tuned StyleTTS2 checkpoint, locally.

The fourth piece of ST2_RECIPE.md: corpus -> train -> fetch -> **infer**.
Lifted from `Demo/Inference_LibriTTS.ipynb` so the maths is the reference
implementation's, with the operational parts a notebook leaves out — batching
over a text file, a fixed seed, and picking the checkpoint by path.

⚠ THE REFERENCE CLIP IS HALF THE OUTPUT, not a formality.
`compute_style()` hands over most of the timbre before the checkpoint does
anything — base model + a good reference already sits at 93.5% of the speaker
ceiling ([[project_st2_speaker_sim_saturates]]) — and the reference also drags
pitch and expressiveness with it ([[project_st2_pitch_follows_style_ref]]). So
comparing two checkpoints means holding the reference FIXED, and comparing two
references tells you nothing about training.

⚠ `alpha`/`beta` mix the diffusion-sampled style with the reference's: 0 is
"reference only", 1 is "sampled only". The notebook's 0.3/0.7 is a reasonable
default for a voice you want to sound like the reference.

    py vb_st2infer.py --ckpt /home/wags/ctmp/st2_crstom_ckpt/epoch_2nd_00000.pth ^
        --ref /home/wags/ctmp/st2_crstom/wavs/<something>.wav ^
        --text "The National Weather Service has issued a tornado warning." ^
        --out /home/wags/ctmp/st2_try/e0.wav

`--textfile` renders one wav per non-empty line instead.

SPDX-License-Identifier: GPL-3.0-or-later
"""
import argparse
import os
import random
import sys
import time
from pathlib import Path

import numpy as np
import torch

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    except (AttributeError, ValueError):
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=r"/mnt/d/__crs/voice_clones/StyleTTS2",
                    help="StyleTTS2 checkout (supplies models.py, Utils/...)")
    ap.add_argument("--ckpt", required=True)
    ap.add_argument("--config", default=None,
                    help="defaults to config.yml beside the checkpoint, then "
                         "the repo's Models/LibriTTS/config.yml")
    ap.add_argument("--ref", required=True, help="reference wav (style)")
    ap.add_argument("--text", default=None)
    ap.add_argument("--textfile", default=None)
    ap.add_argument("--out", required=True,
                    help="wav path, or a directory when --textfile is used")
    ap.add_argument("--skip", type=int, default=0,
                    help="drop the first N lines -- the other half of a "
                         "held-out split, so the same file can feed both the "
                         "corpus and the demand measurement without overlap")
    ap.add_argument("--limit", type=int, default=0, help="0 = no limit")
    ap.add_argument("--resume", action="store_true",
                    help="skip any line whose .wav already exists")
    ap.add_argument("--alpha", type=float, default=0.3)
    ap.add_argument("--beta", type=float, default=0.7)
    ap.add_argument("--dur-scale", type=float, default=1.0,
                    help="multiply every predicted phone duration. >1 slows "
                         "delivery. The model predicts durations from text "
                         "alone and reads a comma-separated list as running "
                         "speech, so a county list comes out rushed; this is "
                         "the direct lever, independent of punctuation.")
    ap.add_argument("--pause-scale", type=float, default=1.0,
                    help="multiply predicted durations of PUNCTUATION/silence "
                         "tokens only, leaving speech rate alone -- longer "
                         "gaps between names without a drawled voice.")
    ap.add_argument("--diffusion-steps", type=int, default=5)
    ap.add_argument("--embedding-scale", type=float, default=1.0)
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    if not a.text and not a.textfile:
        print("need --text or --textfile", file=sys.stderr)
        return 2

    torch.manual_seed(a.seed)
    random.seed(a.seed)
    np.random.seed(a.seed)
    torch.backends.cudnn.benchmark = False
    torch.backends.cudnn.deterministic = True

    repo = Path(a.repo)
    sys.path.insert(0, str(repo))
    os.chdir(repo)          # Utils/* are resolved relative to the checkout

    import yaml
    import librosa
    import torchaudio
    import soundfile as sf
    import phonemizer
    from nltk.tokenize import word_tokenize
    from models import build_model, load_ASR_models, load_F0_models
    from utils import recursive_munch
    from text_utils import TextCleaner
    from Utils.PLBERT.util import load_plbert
    from Modules.diffusion.sampler import (DiffusionSampler, ADPM2Sampler,
                                           KarrasSchedule)

    # ⛔ torch >= 2.6 defaults weights_only=True and every ST2 checkpoint --
    # including the ASR/JDC/PLBERT submodules -- is a full pickle.
    _orig_load = torch.load
    torch.load = lambda *x, **k: _orig_load(*x, **{**k, "weights_only": False})

    device = "cuda" if torch.cuda.is_available() else "cpu"
    cfgp = (Path(a.config) if a.config
            else (Path(a.ckpt).with_name("config.yml")
                  if Path(a.ckpt).with_name("config.yml").is_file()
                  else repo / "Models/LibriTTS/config.yml"))
    # The fetched config names paths that exist on the POD; only the model
    # geometry is read here, so the local Utils/ copies are used regardless.
    config = yaml.safe_load(open(cfgp, encoding="utf-8"))
    print(f"device {device} · config {cfgp}")

    text_aligner = load_ASR_models("Utils/ASR/epoch_00080.pth",
                                   "Utils/ASR/config.yml")
    pitch_extractor = load_F0_models("Utils/JDC/bst.t7")
    plbert = load_plbert("Utils/PLBERT/")

    model_params = recursive_munch(config["model_params"])
    model = build_model(model_params, text_aligner, pitch_extractor, plbert)
    for k in model:
        model[k].eval()
        model[k].to(device)

    whole = torch.load(a.ckpt, map_location="cpu")
    params = whole.get("net", whole)
    loaded = 0
    for key in model:
        if key not in params:
            continue
        try:
            model[key].load_state_dict(params[key])
        except Exception:
            from collections import OrderedDict
            sd = OrderedDict((k[7:], v) for k, v in params[key].items())
            model[key].load_state_dict(sd, strict=False)
        loaded += 1
    for k in model:
        model[k].eval()
    print(f"loaded {loaded}/{len(model)} module(s) from {Path(a.ckpt).name}")

    sampler = DiffusionSampler(
        model.diffusion.diffusion, sampler=ADPM2Sampler(),
        sigma_schedule=KarrasSchedule(sigma_min=0.0001, sigma_max=3.0, rho=9.0),
        clamp=False)
    cleaner = TextCleaner()
    # Ask the cleaner for the ids of the symbols that realise as silence rather
    # than hardcoding indices: the symbol table's order is a detail of whichever
    # StyleTTS2 checkout is on sys.path, and a wrong index would scale a VOWEL.
    PAUSE_IDS = set()
    for chset in (";:,.!?…—", " "):
        try:
            PAUSE_IDS.update(cleaner(chset))
        except Exception:
            pass
    if a.pause_scale != 1.0:
        print(f"pause symbols: {sorted(PAUSE_IDS)}")
    phon = phonemizer.backend.EspeakBackend(
        language="en-us", preserve_punctuation=True, with_stress=True)
    to_mel = torchaudio.transforms.MelSpectrogram(
        n_mels=80, n_fft=2048, win_length=1200, hop_length=300)

    def mask_of(lengths):
        m = torch.arange(lengths.max()).unsqueeze(0).expand(
            lengths.shape[0], -1).type_as(lengths)
        return torch.gt(m + 1, lengths.unsqueeze(1))

    def style(path):
        wave, _sr = librosa.load(path, sr=24000)
        audio, _i = librosa.effects.trim(wave, top_db=30)
        mel = to_mel(torch.from_numpy(audio).float())
        mel = ((torch.log(1e-5 + mel.unsqueeze(0)) + 4) / 4).to(device)
        with torch.no_grad():
            return torch.cat([model.style_encoder(mel.unsqueeze(1)),
                              model.predictor_encoder(mel.unsqueeze(1))], dim=1)

    def render(text, ref_s):
        ps = " ".join(word_tokenize(phon.phonemize([text.strip()])[0]))
        tokens = torch.LongTensor([0] + cleaner(ps)).to(device).unsqueeze(0)
        with torch.no_grad():
            n = torch.LongTensor([tokens.shape[-1]]).to(device)
            tm = mask_of(n).to(device)
            t_en = model.text_encoder(tokens, n, tm)
            bert_dur = model.bert(tokens, attention_mask=(~tm).int())
            d_en = model.bert_encoder(bert_dur).transpose(-1, -2)
            s_pred = sampler(
                noise=torch.randn((1, 256)).unsqueeze(1).to(device),
                embedding=bert_dur, embedding_scale=a.embedding_scale,
                features=ref_s, num_steps=a.diffusion_steps).squeeze(1)
            s, ref = s_pred[:, 128:], s_pred[:, :128]
            ref = a.alpha * ref + (1 - a.alpha) * ref_s[:, :128]
            s = a.beta * s + (1 - a.beta) * ref_s[:, 128:]

            d = model.predictor.text_encoder(d_en, s, n, tm)
            x, _ = model.predictor.lstm(d)
            dur = torch.sigmoid(model.predictor.duration_proj(x)).sum(axis=-1)
            dur = dur.squeeze()
            # Scaling happens BEFORE the round, so a 1.15x on a 3-frame phone
            # is 3.45 -> 3, not 3 -> 3. Rounding first would quantise most of
            # the effect away on exactly the short phones that make speech
            # sound clipped.
            if a.dur_scale != 1.0:
                dur = dur * a.dur_scale
            if a.pause_scale != 1.0:
                # `tokens` holds the cleaned symbol ids; the punctuation and
                # space symbols are the ones that realise as silence.
                sym = tokens.squeeze(0)
                mask = torch.zeros_like(dur, dtype=torch.bool)
                for k, sid in enumerate(sym.tolist()):
                    if k < mask.shape[0] and sid in PAUSE_IDS:
                        mask[k] = True
                dur = torch.where(mask, dur * a.pause_scale, dur)
            pred_dur = torch.round(dur).clamp(min=1)
            aln = torch.zeros(n.item(), int(pred_dur.sum().data))
            c = 0
            for i in range(aln.size(0)):
                aln[i, c:c + int(pred_dur[i].data)] = 1
                c += int(pred_dur[i].data)
            aln = aln.unsqueeze(0).to(device)

            def shift(v):
                if model_params.decoder.type != "hifigan":
                    return v
                w = torch.zeros_like(v)
                w[:, :, 0] = v[:, :, 0]
                w[:, :, 1:] = v[:, :, 0:-1]
                return w

            en = shift(d.transpose(-1, -2) @ aln)
            F0_pred, N_pred = model.predictor.F0Ntrain(en, s)
            asr = shift(t_en @ aln)
            out = model.decoder(asr, F0_pred, N_pred,
                                ref.squeeze().unsqueeze(0))
        # The reference implementation trims 50 samples: the decoder emits a
        # pulse at the tail.
        return out.squeeze().cpu().numpy()[..., :-50]

    ref_s = style(a.ref)
    print(f"reference {Path(a.ref).name}")

    if a.textfile:
        raw = [l.strip() for l in
               Path(a.textfile).read_text(encoding="utf-8").splitlines()
               if l.strip()]
        # ⛔ THE CORPUS TEXT FILES ARE `id|text`. Rendering the line raw makes
        # the phonemizer SPEAK the identifier, and numbering the output by
        # position throws away the only link back to the text that the voice
        # build needs. An id is the part before the first `|` when it has no
        # whitespace; anything else is treated as a whole sentence.
        items = []
        for i, line in enumerate(raw):
            stem, text = f"{i:04d}", line
            if "|" in line:
                head, rest = line.split("|", 1)
                if head and head.split() == [head] and rest.strip():
                    stem, text = head, rest.strip()
            items.append((stem, text))
        items = items[a.skip:]
        if a.limit:
            items = items[:a.limit]

        outd = Path(a.out)
        outd.mkdir(parents=True, exist_ok=True)
        done = skipped = 0
        t_all = time.time()
        for stem, text in items:
            p = outd / f"{stem}.wav"
            if a.resume and p.is_file() and p.stat().st_size > 44:
                skipped += 1
                continue
            t0 = time.time()
            wav = render(text, ref_s)
            sf.write(str(p), wav, 24000)
            # The .txt beside the .wav is what the aligner and the voice build
            # read; without it the render is unusable as corpus material.
            (outd / f"{stem}.txt").write_text(text + "\n", encoding="utf-8")
            done += 1
            if done <= 5 or done % 100 == 0:
                el = time.time() - t_all
                print(f"  {p.name}  {len(wav)/24000:5.1f}s  "
                      f"({time.time()-t0:.2f}s)  [{done}/{len(items)}, "
                      f"{el/done:.2f}s/line, eta "
                      f"{(len(items)-done)*el/done/60:.0f}m]  {text[:48]}")
        el = time.time() - t_all
        print(f"{done} rendered ({skipped} already present) -> {outd}"
              + (f"  ·  {el/60:.1f} min, {el/max(done,1):.2f}s/line"
                 if done else ""))
    else:
        wav = render(a.text, ref_s)
        p = Path(a.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        sf.write(str(p), wav, 24000)
        print(f"wrote {p}  {len(wav)/24000:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
