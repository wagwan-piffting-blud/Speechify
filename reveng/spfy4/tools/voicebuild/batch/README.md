# Batch drivers for the August 2026 voice-build pipeline

Status: historical. These scripts drove a CRS corpus (StyleTTS2 and Qwen renders) from renders to a gated build arm in
August 2026, for CRS Mara. The pipeline was replaced by `spfy_vb_build` (`spfy/src/vb`) and
`en-US/<voice>/build_tools/rebuild.sh`. The build, align and gate steps are PowerShell scripts, and the Python ones
hard-code scratch paths that no longer exist, so none of this runs as is. The analysis tools they call are one
directory up (`../vb_*.py`).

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
