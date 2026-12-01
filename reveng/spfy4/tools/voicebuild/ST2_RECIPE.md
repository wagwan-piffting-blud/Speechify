# StyleTTS2 fine-tune, end to end

Four commands from an aligned CRS corpus to checkpoints on your disk. Every
trap that cost time is encoded in the scripts with the reason beside it; this
file is the map, not the detail.

    vb_st2corpus.py     aligned corpus  ->  24 kHz segments + text_list.txt
    st2_pod_setup.sh    bare pod        ->  deps, pretrained, headless training
    vb_st2phones.py     text_list.txt   ->  train_list.txt / val_list.txt (IPA)
    vb_st2fetch.py      pod             ->  checkpoints, as each one lands

`vb_st2phones.py` runs ON THE POD and `st2_pod_setup.sh` calls it for you —
espeak-ng installs cleanly on Linux and awkwardly on Windows, and one espeak
version for the whole corpus is the point.

---

## 0. Prerequisites

An **aligned** corpus: TextGrids from MFA plus the source mp3s. Gate the text
first — `vb_texttruth.py` — because ST2 will happily learn from labels that do
not describe the audio and nothing downstream will report it.

## 1. Cut segments (local)

```bash
/home/wags/.venvs/speechify/bin/python vb_st2corpus.py --tg-dir /home/wags/ctmp/<voice>_tg8_flat_ob \
    --mp3-dir /mnt/d/__crs/wayback_by_speaker/<speaker> \
    --out /home/wags/ctmp/st2_<voice>
```

Cuts at silence from the word tier, 2–5 s, 24 kHz mono. **Name the output
`st2_<voice>`** — the pod script defaults to `/workspace/st2_<voice>` and a
mismatch is the one thing it cannot guess.

## 2. Bring up the pod

A100 80GB, **CUDA 12.8** image `runpod/pytorch:1.0.2-cu1281-torch280-ubuntu2404`,
100 GB volume at `/workspace`, SSH key in `sshPublicKey`.

⚠ The RunPod **proxy** SSH (`ssh.runpod.io`) authenticates against ACCOUNT keys,
not the pod's `PUBLIC_KEY`. Use the **direct** endpoint from the pod's
`runtime.ports` — it appears a minute or so after the pod reports RUNNING.

⚠ On Windows every `ssh`/`scp` needs:

```powershell
$env:MSYS_NO_PATHCONV=1; $env:MSYS2_ARG_CONV_EXCL='*'
```

Without them Git Bash rewrites `/workspace/...` into
`C:/Program Files/Git/workspace/...` and the remote path becomes nonsense.

## 3. Upload and train

```bash
tar -cf st2_<voice>.tar -C /home/wags/ctmp st2_<voice>
scp -P <port> st2_<voice>.tar st2_pod_setup.sh vb_st2phones.py \
    Configs/config_<voice>.yml root@<ip>:/workspace/
ssh -p <port> root@<ip> 'cd /workspace && tar --no-same-owner -xf st2_<voice>.tar \
    && mv config_<voice>.yml StyleTTS2/Configs/ && ./st2_pod_setup.sh <voice>'
```

⚠ `--no-same-owner`: a tar written on Windows carries a uid no Linux box has,
and GNU tar exits non-zero over it **after extracting every file correctly**.
That looks exactly like a failed transfer.

The script is idempotent — rerun it to check status or restart a dead trainer.

## 4. Fetch checkpoints as they land

```bash
/home/wags/.venvs/speechify/bin/python vb_st2fetch.py --host <ip> --port <port> \
    --remote /workspace/Models/<voice> --out /home/wags/ctmp/st2_<voice>_ckpt
```

A file is fetched only once its size has been identical for 5 s, so a 771 MB
checkpoint is never scp'd mid-write. Downloads to `.part` and renames on
success.

---

## The config, and the two numbers that are not defaults

Start from `Configs/config_ft.yml` and change the paths, then:

| key | ship | use | why |
|---|---|---|---|
| `batch_size` | 8 | **8** | 16 × `max_len` 400 OOMs an 80 GB A100 |
| `save_freq` | 5 | **1** | speaker similarity saturates by epoch 2 — pick by ear, not by schedule |
| `slmadv_params.min_len` | 400 | **200** | see below |
| `diff_epoch` / `joint_epoch` | 10 / 30 | **4 / 8** | those are tuned for 1 h of data; scale to yours |

⛔⛔ **`slmadv_params.min_len` is the one that silently does nothing.**
`Modules/slmadv.py` takes `max(min(output_lengths)/2 - 1, min_len // 2)` as a
**per-sample** floor and returns `None` unless two samples in a batch clear it.
At the shipped 400 that floor is 200 mel frames; a CRS corpus medians ~216 and
only **0.5%** exceed 400. Donna's run logged `DiscLM`/`GenLM` nonzero
**zero times** across two full joint epochs. At 200 the floor is 100 frames and
100% of segments clear.

Check it in the log: those two stay 0.00000 until `joint_epoch`, then they must
move. If they do not, the phase is inert and the epochs after it are identical
to the ones before. Confirmed alive on crstom at display epoch 9:
`DiscLM 0.43424`, `GenLM 0.30907`.

⛔ **`SLoss` IS A DEAD COLUMN — do not gate on it.** `s_loss = 0` at
`train_finetune.py:344` is the only assignment in the whole file, and line 546
prints that zero; `train_second.py` never sets it either. It reads 0.00000 for
the entire run no matter what the joint phase does, so reading it as a gate
condemns a healthy run.

⚠ **The joint phase costs ~1.9x per step.** Measured on crstom: 2.7 s/step for
epochs 1-8, **5.2 s/step** from epoch 9, so ~55 min/epoch becomes ~106. Each
step gains a second full generator pass (`slmadv`, line 487), WavLM over both
real and generated waveforms, and two extra backwards (lines 500, 539). Price
the remaining epochs at the JOINT rate, not the rate the run has been showing.

## Reading the run

    Epoch [1/20], Step [40/1213], Loss: ..., Sty Loss: 0.00000, Diff Loss: 0.00000

`Sty`/`Diff` at zero before `diff_epoch` and `DiscLM`/`GenLM` at zero
before `joint_epoch` are correct. After those epochs they are the gate.

⭐ **`diff_epoch` / `joint_epoch` are 0-indexed against a 1-indexed log.**
`diff_epoch: 4` first prints nonzero `Sty`/`Diff` on the line that reads
`Epoch [5/20]`, and the checkpoint carrying it is `epoch_2nd_00004.pth`. Do not
read epoch 4 as a failure.

⭐ **The confirmation that survives a mangled log is the FILE SIZE.** Checkpoints
jump when the diffusion optimizer state first hits disk — 2040 MB → 2242 MB on
crstom. A log column can be a formatting artifact; 202 MB cannot.

## Rendering the synthesis corpus

Once a checkpoint is chosen, batch the general-prose lines through it:

    py vb_st2infer.py --ckpt <ckpt> --ref <fixed reference wav> \
        --textfile texts_brown.txt --out <dir> --resume

Measured **0.19 s/line** on a 4070 Ti SUPER, so 2,588 lines is ~8 minutes.

- Lines may be `id|text`; the id becomes the output stem and a **`.txt` sidecar
  is written beside every `.wav`**, which is what MFA and the voice build read.
  Without the split the phonemizer speaks the identifier aloud.
- `--skip N` / `--limit N` carve the file. ⛔ **Whatever slice becomes corpus
  must NOT be the slice `vb_pickmap`/`vb_demandmap` measure against** — text
  folded into a corpus asks for exactly the contexts it created, and calling
  that a demand measurement is circular. Mara rendered lines 1-1000 and held
  1,588 out (`--skip 1000` on both measuring tools).
- `--resume` skips any line whose `.wav` already exists, so an interrupted batch
  costs only what it had not reached.
