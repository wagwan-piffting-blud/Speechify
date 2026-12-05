# tombwe: Tom- and Ava-trained 8 → 16 kHz bandwidth extension

Speechify's voices mostly exist only at 8 kHz G.711 µ-law (`<voice>8.vdb`). This folder makes a 16 kHz bank
(`<voice>16.vdb`) from one. It is how `en-US/tom/tom16.vdb` was made (2026-10-29), and it works on any 8 kHz voice.

An [AP-BWE](https://github.com/yxlu-0102/AP-BWE) model learned to turn "Nuance Vocalizer Expressive Tom through the
tom8 channel" back into the clean 22 kHz Nuance recordings. Nuance Tom is the same speaker as Speechify Tom; his
prosody differs, so he is used only as a timbre teacher. A second model, taught by Nuance Ava through the jill8
channel, is for female voices (see [Teachers](#teachers)).

| bank | model | date |
|---|---|---|
| `en-US/tom/tom16.vdb` | Tom-taught | 2026-10-29 |
| `es-MX/javier/javier16.vdb` | Tom-taught | 2026-12-04 |
| `en-US/jill/jill16.vdb` | Ava-taught | 2026-12-05 |

## Making a 16 kHz bank

AP-BWE is a git submodule: fetch it once after cloning (or clone with `--recursive`).

```
git submodule update --init reveng/voice_cloning/tombwe/AP-BWE
cd reveng/voice_cloning/tombwe
python build_vdb_8k.py ../../../es-MX/javier/javier8.vdb /tmp/javier16.vdb                            # male voice
python build_vdb_8k.py ../../../en-US/jill/jill8.vdb /tmp/jill16.vdb --ckpt checkpoint/ava/g_00020000  # female voice
```

- Per recording: the 8 kHz audio ×2 below 4 kHz, unchanged. Above 4 kHz, the model's own 1–3 kHz band is shifted up
  by 3 and 5 kHz and shaped to the model's smoothed 4–8 kHz envelope ("SBR top only", `sbr.py`). The model's own
  4–8 kHz band was noise-like on vowels.
- Then a downward expander on the added band against pause hiss (`hb_gate`), a 50 Hz zero-phase high-pass (tom8
  carries slow pressure drifts that click when a unit is cut mid-drift), and a look-ahead limiter.
- Recordings shorter than 2,048 samples at 16 kHz stay as the 8 kHz audio ×2.
- Same entry names. Every 16 kHz entry is exactly twice its 8 kHz length, so the voice's `.vin` addresses the new
  bank unchanged.
- Written as SPZ (lossless; `en-US/crysmara/build_tools/spz.py`). Every entry is decoded back and compared before the
  file is kept. `--pcm16` writes linear PCM16 instead.
- About 2 minutes per voice on an RTX 4070 Ti SUPER. Needs PyTorch with CUDA, SciPy, NumPy and tqdm (the speechify
  venv has them).

**On voices other than Tom** (2026-12-04, 200 recordings each, against real 16 kHz recordings): the band below 4 kHz
is unchanged (correlation 0.9999). The added band is quieter than a real recording: median −10.9 dB on MikeCraig
(male) and −17.2 dB on CrysMara (female). It is also less harmonic (voiced flatness 4.2–7 kHz 0.46 vs 0.22 and 0.34
vs 0.14). Expect a brighter sound than 8 kHz, still duller than a real 16 kHz recording, more so for female voices.

On a woman's voice the Tom-taught model leaves the S sounds without their top. Over the S frames of 300 held-out
CrysMara recordings, the 4–8 kHz band sits +4.1 dB over her 3–3.9 kHz band in the real recordings but −13.7 dB after
the Tom-taught model, and Jill sounded as if she had a lisp. A noise fill shaped like CrysMara's real S restored the
level (+1.1 dB on Jill) but the lisp stayed; the Ava-taught model fixed it by ear.

## Teachers

| model | teacher | channel (EQ reference) | for | CrysMara, all speech, added band minus real | S frames |
|---|---|---|---|---|---|
| `checkpoint/g_00020000` | Nuance Tom (8.36 h) | tom8 | male voices | −11.1 dB | −13.7 dB |
| `checkpoint/ava/g_00020000` | Nuance Ava (9.30 h) | jill8 | female voices | −5.9 dB | −10.8 dB |

Both are the generator after 20,000 steps (114 MiB each, Git LFS), with the same `config.json`. Only the generator is
kept; resuming training needs the discriminator (`do_*`) too.

- **Tom:** the one shipped. The 60k run sounded the same to the user. Its 4–8 kHz LSD on held-out data plateaued after
  about 10k steps (0.936 at 20k, 0.907 at 60k).
- **Ava** (2026-12-05): held-out 4–8 kHz LSD 1.002 at 10k, 0.989 at 20k. Ava's own S is darker than CrysMara's (−3.3 dB
  over 3–3.9 kHz in her recordings); the model gives −7.6 dB on them. On Jill's S frames the 4–8 kHz band went from
  −10.2 dB (Tom-taught) to −7.1 dB, centroid 5,293 → 5,467 Hz. The user: "That's much better".

## Paths

`tb_paths.py` holds every location, each movable with an environment variable:

| what | variable | default |
|---|---|---|
| teacher voice for prep / training | `BWE_VOICE` | `tom` (or `ava`) |
| the VE install (voicebank `.dat` files) | `VE_DIR` | `/home/wags/Documents/VocalizerVE/VE` |
| the VE voicebank tools (`ve_extract_v2.py`) | `VE_VOICEBANK` | `/home/wags/Documents/VocalizerVE/voicebank` |
| training data (needs the Nuance voicebank) | `VE_TOM_WORK`, `VE_AVA_WORK` | `<temp>/nuance_tom`, `<temp>/nuance_ava` |
| listening pages, caches, rebuilt banks | `TOMBWE_SCRATCH` | `<temp>/tombwe` |
| the 2026-10 AudioSR `tom16.vdb` (PCM16), no longer in the repo | `TOMBWE_AUDIOSR16` | `<scratch>/audiosr_tom16.vdb` |
| spfy_synth for `spfy_ab.py` | `SPFY_SYNTH` | the Linux i386 build |
| AT&T NaturalVoices 5.1 Tom tree for `att_ab_page.py` | `ATT_T51` | `/home/wags/ctmp/t51` |

`python tb_paths.py tom8` decodes `en-US/tom/tom8.vdb` to `<scratch>/tom8_f32.npy`. The October diagnostics and
listening pages read that file. `python tb_paths.py ref8` decodes the teacher's channel reference (`jill8_f32.npy`
for Ava), which `prep.py eq` and `check` read.

## Training (needs the Nuance Vocalizer Expressive voicebank, not in the repo)

For Ava, set `BWE_VOICE=ava VE_AVA_WORK=/home/wags/ctmp/nuance_ava` for every step. `prep.py` works long chains in
pieces of at most 600,000 frames (Ava's recordings are one 9.3 h chain; all of Tom's are shorter).

| step | command | output under `VE_<VOICE>_WORK` |
|---|---|---|
| 1. extract | `ve_extract2 DAT OUT TAIL` from the VocalizerVE voicebank tools (Tom `0xEE8F2C`, Ava `0x32972D8`) | `ve_<voice>_v2c/stream.raw`, `chains.csv` |
| 2. targets | `python prep.py targets` | `tombwe/data/hr16.f32` (16 kHz float32), `spans.json` (10 s blocks; every 20th is validation) |
| 3. channel | `python prep.py eq` | `eq_fir.npy` (ref8 / teacher long-term spectrum, 1/3-octave), `level.json` |
| 4. sanity | `python prep.py check` | spectrum after EQ against ref8, hiss-gate effect, check WAVs |
| 5. train | `python train_tom.py --max_steps 20000` | `tombwe/cp_<voice>/g_*`, `do_*`, TensorBoard `logs/` (needs `tensorboard`) |
| 6. listen | `python demo_page.py CKPT [NAME]` | `<scratch>/listen/NAME/` |

- **Targets:** chains decoded, then a Wiener gate above 4 kHz against the ADPCM noise level (floor −10 dB), then
  22.05 → 16 kHz.
- **Channel (`degrade.py`):** EQ FIR → level (+3 dB, ±4 dB random) → 16 → 8 kHz → exact G.711 µ-law → back to 16 kHz.
  The target carries the same level, so the model is level-preserving.
- **Speed:** 0.16–0.2 s per step at batch 16 × 0.5 s on an RTX 4070 Ti SUPER; Ava's 20k steps took 45 minutes.

## Other scripts

- `build_vdb.py`: the original `tom16.vdb` builder. It wrote into a copy of the AudioSR bank. `build_vdb_8k.py`
  replaces it.
- `att_bwe_pack.py`, `att_bwe_verify.py`, `att_ab_page.py`: the same expander applied to the AT&T NaturalVoices
  Tom archive (needs `~/Documents/ATTTomMara`).
- `sbr.py CKPT`, `band_flat.py`, `calib_harm.py`, `hb_levels.py`, `hb_trend.py`, `diag_floor.py`, `env_check.py`,
  `edge_check.py`, `lf_check.py`, `lf_plot.py`, `pause_check.py`, `pause_timeline.py`, `zero_runs.py`,
  `zoom_plot.py`, `ab_check.py`, `ab_lag.py`, `same_wav.py`, `verify_vdb.py`, `indomain_page.py`, `spfy_ab.py`:
  the October 2026 measurements and listening pages. Those that read `tom16.vdb` as PCM16 need the AudioSR bank
  (`TOMBWE_AUDIOSR16`), because the shipped `tom16.vdb` has been SPZ since 2026-11-14.

## AP-BWE

A git submodule at `AP-BWE/`: https://github.com/yxlu-0102/AP-BWE pinned to commit `751710f` (MIT,
`AP-BWE/LICENSE`). Unmodified; the scripts here put it on `sys.path` and import `models`, `datasets`, `env` and
`utils` from it. `train_tom.py` replaces its `train/train_16k.py`: it adds the Tom dataset and a step budget, and
fixes an unbound `cp_g` when the checkpoint folder does not exist yet. None of AP-BWE's published weights are used
(`AP-BWE/weights_LICENSE.txt` covers those); the models here are our own, in `checkpoint/`.
