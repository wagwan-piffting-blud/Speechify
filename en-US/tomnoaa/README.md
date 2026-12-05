# TomNOAA: Tom with his NOAA Weather Radio audio put back

TomNOAA is the Speechify 3.0.5 Tom (`../tom/`) changed in two ways, both toward the Tom that NOAA Weather Radio broadcast with Speechify 2.1.5:

- **His recordings.** 27 gaps that the 3.0.5 voice cut out of its recordings, but that 2.1.5 still played on air, are put back, and there is one new recording, `zz_noaa_new_radar_in2`, cut from a NOAA Weather Radio warning.
- **A Speechify 2 model.** `tomnoaa.s215` is a learned 2.1.5 selector for this voice, trained on the broadcasts to pick his units the way 2.1.5 did. Speechify 2 mode uses it in place of the 3.0.5 selector.

His VCF is Tom's, with the name set to `Tom_-_NOAA`; catalogs and the GUI show it as "Tom - NOAA". He replaced CRS Tom on 2026-12-01.

---

## Use him

```sh
spfy_synth tomnoaa "Doppler radar indicated a severe thunderstorm." out.wav --s2m          # Speechify 2 mode, 8 kHz
spfy_synth tomnoaa "Doppler radar indicated a severe thunderstorm." out16.wav --s2m --16k  # the same, 16 kHz
spfy_synth tomnoaa "Doppler radar indicated a severe thunderstorm." plain.wav --no-s2m     # stock 3.0.5 selection
```

- **Speechify 2 mode** is the reason to use him. It is off by default in a fresh clone or a release install: create an empty `.s2m-enable` file in this folder to make it the default. That file is gitignored and not in the release zip.
- **With the mode off**, he speaks as Tom does. On 2026-11-30, spfy rendered 600 of 600 sentences from NOAA clip texts identically with TomNOAA and with Tom (`reveng/s215/restore_gate2.py`, 8 kHz).
- **SAPI:** he appears as "Speechify - tomnoaa". With Speechify 2 mode on, SAPI plays his 16 kHz bank.
- **Original Speechify 3.0.5:** not tested. It could only play the 8 kHz bank without the model.

[../README.md](../README.md) covers spfy, SAPI and the original engine for every voice, and [SPFY_README.md](../../SPFY_README.md#speechify-2-mode) describes Speechify 2 mode.

---

## What is in this folder

| File | Size | What it is |
|---|---|---|
| `tomnoaa.vin` | 34.2 MB | 169,715 half-phone units: Tom's 169,579 plus 136 (122 for the gaps, including 15 unreachable filler units that keep later units on their odd/even positions, and 14 for the new recording). Tom's v6 unit layout (29-byte records). |
| `tomnoaa8.vdb` | 59.5 MB | 8 kHz u-law: Tom's 8,138 recordings, 26 of them with gaps filled, plus `zz_noaa_new_radar_in2`. Both engines' format. |
| `tomnoaa16.vdb` | 171.2 MB | 16 kHz bank in SPZ1 (lossless coding), Git LFS. Tom's `tom16.vdb` with the changed recordings re-coded and the new one added. spfy only. |
| `tomnoaa8.pmindex`, `tomnoaa8.pmdata` | 1.4 MB, 1.5 MB | Pitch marks, renumbered from Tom's, for Speechify 4 mode (deprecated) |
| `tomnoaa.vcf` | 47 KB | Tom's VCF with `name` set to `Tom_-_NOAA` |
| `tomnoaa.s215` | 189.1 MB | Speechify 2 model for these 169,715 units, Git LFS. The 2026-12-05 model. |
| `tomnoaa.s2r` | 4 KB | 94 phrase rules, applied to the text while the model speaks: mostly the pauses 2.1.5 made on air that 3.0.5 does not (for example "warning for, northern"). CrysMara's `crysmara.s2r` holds the same 94 rules. |

The 16 kHz audio is expanded from the 8 kHz audio by the Tom-taught bandwidth-extension model that made `tom16.vdb` ([reveng/voice_cloning/tombwe](../../reveng/voice_cloning/tombwe/README.md)). Only the restored stretches and the new recording are new; every other entry is `tom16.vdb`'s, copied untouched.

---

## The gaps and the new recording

A gap is a place where two units are neighbours in Tom's unit list but not in his audio: SpeechWorks cut the stretch between them out of the 3.0.5 voice. Where 2.1.5 plays straight through such a place in the broadcasts, the missing audio is recoverable. The 27 that went back:

| Audio from | Gaps |
|---|---|
| 2.1.5 broadcast clips, located to the sample against the 20 ms of the recording Tom's file keeps on each side | 16 |
| Tom's own file: gaps of 40 ms or less, where the two kept 20 ms pieces overlap | 10 |
| RealSpeak Solo v4 Tom (2006), which still holds the stretch (`weather2_005`) | 1 |

The new recording is 592 ms, 14 units: the "radar in-" of "Doppler radar indicated" as 2.1.5 played it, audio that no retail recording holds. Its units join their own contexts' candidate lists and get join costs along the recording only, with no pair into or out of it.

---

## How he was built

The scripts are in `reveng/s215/`, which belongs to the Speechify 2 model work. They read their inputs from outside the repository (the NOAA clip archive, the 2.1.5 decodes and the build area of that work), so they document the build rather than reproduce it from a clone.

1. **Gap audio.** `hole_final.py` recovers the audio of every gap 2.1.5 plays through (`hole_restore.py` is its per-gap ear check). `gap_in_scansoft.py` found the one gap taken from RealSpeak Tom.
2. **Gap units.** `hole_units.py` cuts each accepted gap into half-phone units; `filler_plan.py` places the filler units.
3. **Voice with gaps** (2026-11-26). `tom_restore_build.py` writes the VIN, 8 kHz VDB, pitch marks and VCF from `en-US/tom/`; `tom16_restore_build.py` writes the 16 kHz bank. `restore_b.sh` runs both, with `spfy_vb_verify` and `restore_gate2.py`.
4. **New recording** (2026-11-30). `new_piece.py` cuts the piece out of the 2.1.5 clip and `piece_units.py` gives it its units. `tom_piece_build.py` adds it as a recording and `tom_piece16.py` makes its 16 kHz entry. `restore_piece_run.sh` runs these two, checks the result, and trains the first model, which is the one in the 2026-12-01 release.
5. **Name.** `vcf_rename.py` sets the VCF name.
6. **Model** (2026-12-05). `s215_smooth5_mtcuf.py` builds the current `tomnoaa.s215`.
7. **Phrase rules.** `tomnoaa.s2r` started from `en-US/tom/build_tools/make_s2r.py`, which writes 89 rules; the file now holds 94, so rerunning the generator does not reproduce it.

---

## Known limits

- **The model is a Git LFS file.** A clone made without Git LFS has a small pointer in its place, and Speechify 2 mode falls back to the 3.0.5 selector with a note (SAPI speaks nothing). The same goes for the 16 kHz bank.
- **Not tested with Speechify 3.0.5,** and not yet in the parity gate.
- **The 2026-12-01 release has the earlier model.** The 2026-12-05 one is in this repository only.
- **The 16 kHz bank is modelled, not recorded.** Above 4 kHz it is the bandwidth-extension model's guess, as for `tom16.vdb`.
- **The containers still carry SpeechWorks' 2003 `LIST/INFO`** (copyright and build date) in the VIN and both VDBs, although they now hold recovered broadcast audio, one RealSpeak stretch and a broadcast recording.
