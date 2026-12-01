# Batch drivers for the voice-build pipeline

Copied out of `/home/wags/ctmp/qwen/` and `/home/wags/ctmp/vb_rvcrun/` on 2026-08-21, when
`/home/wags/ctmp` was swept from 988 items to 49. These are the scripts that actually
drive a corpus from renders to a gated arm; the analysis tools they call live
one directory up in `../vb_*.py`.

⚠ They carry absolute `/home/wags/ctmp` paths, because that is where the corpora live.
This copy is the durable record and the thing to read; the working copies stay
under `/home/wags/ctmp` and are what `RESUME.md` §5 invokes.

## The pipeline, in order

| step | script | note |
|---|---|---|
| render | `render_pitch_batch.py` | resumable per LINE, not per reference |
| gate the batch | `check_pitch_batch.py` | register separation, truncation |
| gate the dial | `early_transfer.py` | paired within-clip, runs on a partial batch |
| stage | `prep_stage.py` → `stage_batch.py --src` | strips the `st2_` prefix once |
| labs | `make_labs_dir.py` | FE spelling, not the .txt word |
| fold in | `foldin_pitch.py` | hardlinks; leaves the shipped tree pristine |
| f0 | `../vb_f0.py --method harvest --f0-min --f0-max` | ⛔ never the auto range |
| check f0 | `f0_clip_check.py`, `f0_register_check.py` | ceiling effect, spread survival |
| dict | `../vb_dict.py` **without** `--canonical` | see `oov_check.py` |
| align | `align.ps1 -Dict -Wav` | both are required |
| build | `build_arm.ps1` | gates S4; `build_bo.ps1` alone does not |
| gates | `gate_arms.ps1` | durtexpand + edgef0 + seamf0 + pitchcmp + verify |
| listen | `render_plain.ps1` | plain renders, no A/B |

## Traps these scripts exist to close

Every one of these shipped a wrong result before it was fixed:

- `vb_finalfix` without `--wav-dir` reported "nothing extended" and exited 0 on
  3,175 skipped files.
- `vb_f0`'s auto range stored a wide-register corpus **8.3 st flat** with no
  error.
- `spfy_vb_verify` reports **42 passed, 0 failed** on a VIN whose `hash` chunk
  was never written, because the VIN is written before S4 JOIN.
- `stage_batch.py` prepends `st2_`; stems that already carry it become
  `st2_st2_*`, which still passes the `is_rvc` prefix test.
- `vb_dict --canonical` keys on the `.txt` word while `make_labs_dir` writes the
  FE spelling, so every FE-respelled word aligned to `spn`.
- `vb_pitchcmp --text` takes literal text; given a path it speaks the path and
  prints an empty table.

## Interpreters

- `/home/wags/.venvs/speechify/bin/python` has everything these scripts import:
  `parselmouth` (needed by `vb_seamf0` / `vb_pitchcmp`), `numpy`, `soundfile`,
  `pyworld` and `librosa`.
- The system `/usr/bin/python3` lacks `parselmouth`, `soundfile`, `pyworld` and
  `librosa`, so these scripts fail on import there.
