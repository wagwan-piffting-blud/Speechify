# voice_cloning

This folder now holds one thing: `tombwe/`, the pipeline that makes a 16 kHz bank (`<voice>16.vdb`) from a voice's
8 kHz bank (`<voice>8.vdb`).

## tombwe

An [AP-BWE](https://github.com/yxlu-0102/AP-BWE) bandwidth-extension model, taught by a Nuance Vocalizer Expressive
voice (Tom for male voices, Ava for female ones), adds the 4-8 kHz band to each recording. The 8 kHz audio below
4 kHz is kept unchanged and every 16 kHz entry is exactly twice its 8 kHz length, so the voice's `.vin` addresses the
new bank as is. It made `en-US/tom/tom16.vdb`, `es-MX/javier/javier16.vdb` and `en-US/jill/jill16.vdb`.

How to build a bank, train a model, and what each script does: [tombwe/README.md](tombwe/README.md). AP-BWE is a git
submodule (`git submodule update --init reveng/voice_cloning/tombwe/AP-BWE`).

## What used to be here

Until 2026-12 this folder also held the March 2026 "voice skin" recipe: RVC timbre transfer onto Tom's recordings to
make the AI Mara and Craig voices, with AudioSR and FlashSR upscales as RVC input. That approach was dropped, and its
scripts and WAV folders (`rvc_batch.py`, `audiosr_batch.py`, `tom_16k/`, `rvc_input_flashsr/` and others) were
removed. What was tried and why it was dropped is in [../HISTORY.md](../HISTORY.md); the files remain in git history.
