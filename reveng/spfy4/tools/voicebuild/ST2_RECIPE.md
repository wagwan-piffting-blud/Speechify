# StyleTTS2 corpus for CRS Mara (historical)

Status: historical. This is how the StyleTTS2 renders behind CRS Mara (2026-08) were made. No current voice build
re-runs it; CRS Mara was superseded on 2026-10-20 and is kept as the build template (`en-US/crsmara/`). The scripts
named here are still in this folder.

## What was done

CRS Mara had 304 real broadcast recordings (NOAA Weather Radio archives, 16 kHz MP3). StyleTTS2 was fine-tuned on
those 304, then made to read general and weather text, giving 9,382 rendered recordings
(`en-US/crsmara/README.md`, "What she is made of").

1. `vb_texttruth.py` gated the transcripts first: StyleTTS2 learns from labels that do not describe the audio and
   nothing downstream reports it.
2. `vb_st2corpus.py` cut the MFA-aligned recordings at word-tier silences into 2-5 s, 24 kHz mono segments plus
   `text_list.txt`.
3. Training ran on a rented A100 80 GB (CUDA 12.8 PyTorch image). `st2_pod_setup.sh` installed the dependencies and
   pretrained models and started training headless; it runs `vb_st2phones.py` on the pod so one espeak-ng version
   phonemises the whole corpus. `vb_st2fetch.py` copied each checkpoint back once its size had been stable for 5 s.
4. `vb_st2infer.py` rendered the text lines (`id|text`, a `.txt` sidecar per `.wav` for MFA and the voice build),
   about 0.19 s per line on an RTX 4070 Ti SUPER.

## Settings that were not the StyleTTS2 defaults

Starting from `Configs/config_ft.yml`:

| key | shipped | used | why |
|---|---|---|---|
| `batch_size` | 8 | 8 | 16 with `max_len` 400 ran out of memory on the 80 GB A100 |
| `save_freq` | 5 | 1 | speaker similarity saturated by epoch 2; checkpoints were picked by ear |
| `slmadv_params.min_len` | 400 | 200 | at 400 the SLM adversarial phase never ran (see below) |
| `diff_epoch` / `joint_epoch` | 10 / 30 | 4 / 8 | the defaults assume about 1 h of data |

- `slmadv_params.min_len`: `Modules/slmadv.py` returns `None` unless two samples in a batch exceed
  `max(min(output_lengths)/2 - 1, min_len // 2)` mel frames. CRS segments median about 216 frames and only 0.5% exceed
  400, so at the default `DiscLM`/`GenLM` stayed zero for whole joint epochs. At 200 every segment clears it. Check
  that both columns move after `joint_epoch`.
- `SLoss` is always 0.00000 in `train_finetune.py` (it is assigned once, to zero); do not gate on it.
- The joint phase costs about 1.9x per step (2.7 s/step before, 5.2 s/step after on crstom).
- `diff_epoch` / `joint_epoch` are 0-indexed against a 1-indexed log: `diff_epoch: 4` first shows nonzero
  `Sty`/`Diff` on the `Epoch [5/20]` line. The checkpoint size jump (2040 MB to 2242 MB on crstom) confirms the
  diffusion phase started.
- The text slice rendered into the corpus must not be the slice `vb_pickmap` / `vb_demandmap` measure demand against:
  Mara rendered lines 1-1000 and held out 1,588 (`--skip 1000` on both measuring tools).
