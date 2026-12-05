# reveng/spfy4

Status: deprecated. Kept in place because current pipelines still import about 20 of its files (listed below).
Nothing else here is run by a current build, test or CI job.

## What this was

Two pieces of work from June to August 2026 share this folder:

- **The Speechify 4 investigation.** The working theory was that NOAA Weather Radio's later Tom audio came from an
  unreleased "Speechify 4". The tools compare "S3-era" and "S4-era" NOAA audio (`era_*`, `uid_*`, `unit_*`,
  `s3_s4_*`, `s4_*`, `provenance_*`, `channel_*`, `prosody*`, `psola_*`, `spfy4m/`), decode ScanSoft RealSpeak
  Solo 4 Tom data (`codsb_*`, `synth_*`, `useld_*`, `voicepack_probe.py`), reverse the front end's phoneme blob
  (`fe_blob_*`, `fe_dir_*`, `fe_escape_test.py`) and harvest NOAA audio from the Wayback Machine with matching
  product text from IEM (`wb_*`, `wayback/`, `crs_*`, `triage_*`). The conclusion, that Speechify 4 never existed,
  is in `SPEECHIFY_2_FINDINGS.md`. What came out of it is Speechify 4 mode in the engine, a prosody and LP-PSOLA
  pitch stage that stays opt-in (`--s4` / `-4`, `\!s4m`, `SPFY_4_MODE`; defaults in `spfy/src/cli/spfy_synth.c`).
  History: `reveng/HISTORY.md`.
- **The Python voice builder** in `tools/voicebuild`, which built CRS Mara (2026-08-21) and CRS Tom (2026-08-22) and
  was then ported to C as `spfy_vb_build` (`spfy/src/vb`). Current voices are built with `spfy_vb_build` and
  `en-US/<voice>/build_tools`. `tools/voicebuild/ST2_RECIPE.md` records how the StyleTTS2 corpus behind CRS Mara
  was made; `tools/voicebuild/batch/README.md` lists the traps the August batch drivers closed.

`SPEC_S2_feat.md` (the `feat` chunk) and `SPEC_S4_hash.md` (the `hash` join-cost table) are stage notes for the
builder and describe the live C code in `spfy/src/vb` and `spfy/src/usel/hash_build.c`.

## What current code still uses

| file | used by | how |
|---|---|---|
| `tools/voicebuild/vb_vin.py` | 25 `reveng/s215` scripts: 20 import it directly (`ccos_cmp`, `field_rules`, `filler_plan`, `prsl_audit`, `rank_fit`, `rec_text`, `restore_crysmara_for_vdb`, `s215_bulk_mtcuf`, `s215_landmine_scan`, `tom16_restore_build`, `tom_chain`, `tom_choice`, `tom_decode`, `tom_piece16`, `tom_piece_build`, `tom_restore_build`, `unit_info`, `vin_fields`, `voice_struct_probe`, `vote_alts_pass`), 5 through those (`s215_bulk_build`, `s215_smooth2_bulk`, `s215_smooth5_mtcuf`, `s215_smooth_cohesion`, `s215_vin_unprune_and_kd`) | absolute `sys.path` insert |
| `tools/voicebuild/vb_fecap.py`, `vb_spcap.py`, `vb_f0.py` | `en-US/crysmara/build_tools/mk_corpus16.py`, `en-US/mikecraig/build_tools/mk_corpus14.py`; `spfy_vb_build` tells the user to run them | subprocess, absolute path |
| `tools/voicebuild/vb_fe.py` | the same two `mk_corpus*` scripts (`parse_words`) | import |
| `tools/voicebuild/vb_fesrc.py` | `vb_fe.py` | import |
| `tools/voicebuild/vb_seamf0.py` | the audible-seam measurement that `spfy_vb_build`'s help text and `spfy/src/vb/vb_stages.c` quote | run by hand |
| `tools/voicebuild/vb_pitchcmp.py`, `vb_durstat.py` | `vb_seamf0.py` | import |
| `tools/voicebuild/vb_build1.py`, `vb_ckls.py`, `vb_prsl.py`, `vb_listen.py` | within the live set: `vb_durstat.py` imports `vb_build1`, `vb_prsl`, `vb_listen`; `vb_build1.py` imports `vb_ckls`, `vb_prsl`, `vb_listen`; `vb_genlang.py` imports `vb_listen`. `vb_build1.py` is also the reference the C builder in `spfy/src/vb` was ported from | import |
| `tools/voicebuild/vb_genlang.py` | generated `spfy/src/vb/vb_lang_enus.c` (`spfy/src/vb/vb_lang.h`, `spfy/src/vb/CMakeLists.txt`) | re-run only to regenerate |
| `tools/voicebuild/vb_genvcf.py` | generated `spfy/src/vb/vb_vcf_enus.c` | re-run only to regenerate |
| `tools/voicebuild/vb_stemclass.py` | Python mirror of `spfy_vb_stem_is_synth()` (`spfy/src/vb/vb_chunk.h`); `--verify-against-c` compiles the C function and fuzzes both | run by hand |
| `tools/vcf_variant.py` | `en-US/crysmara/build_tools/mara_rc.py`; `vcf_editor.py` (fallback after `en-US/crsmara/build_tools`) | `sys.path` insert |
| `tools/vin_units.py` | `en-US/crysmara/build_tools/vdb_overrun.py` | `sys.path` insert |
| `tools/wayback/paths.py` | `vb_fecap.py`, `vb_spcap.py`, `vb_f0.py`, `vb_fe.py`, `vb_vin.py`, `vb_listen.py` and other `voicebuild` tools | `sys.path` insert |

`viz/parsers/voice.py` ported its readers from `vb_vin.py`, `vb_ckls.py` and `vb_hashio.py`; it does not import
them.

### Known defects in the live set

- `vb_fecap.py` reads `reveng/spfy4/data/vb_corpus.json` even when given `--texts-dir`, so the FE step of
  `mk_corpus16.py` / `mk_corpus14.py` only works where that local file exists. Its default `--dir`
  (`reveng/en-US/jillrt/output/render`) does not exist.
- `vb_fe.py` hard-codes `spfy_fe_text2tagged.exe`, `spfy_fe_host_dump.exe` and `spfy_synth.exe`, and `vb_listen.py`
  hard-codes `spfy_synth.exe`, so those entry points fail on Linux. `mk_corpus*` only call `vb_fe.parse_words`,
  which is pure Python.
- `vb_fesrc.py` pins its synth binary to one local build directory.
- The voice-builder scripts here and in `en-US/*/build_tools` reach this folder by absolute path.

### Duplicates and drift

- `tools/gen_pitchmarks.py` and `tools/gen_pitchmarks_real.py` are byte-identical to the copies in `spfy/tools/`.
  Every importer of `gen_pitchmarks_real` resolves to `spfy/tools`, so these two are not imported by anything.
- `tools/vcf_variant.py` and `voicebuild/{vb_vin, vb_ckls, vb_prsl, vb_pickmap, vb_shipvcf, vb_vcfarm, vb_hashpad}.py`
  are byte-identical to the copies in `en-US/crsmara/build_tools/` (checked 2026-12-05).
- Three copies have drifted from `en-US/crsmara/build_tools/` and nobody has decided which is canonical:
  - `vb_keepspans.py`: 437 lines here, 296 there. This copy is newer: it adds `--keep-words-max`, `--keep-phrases`,
    `--keep-phrase-max` and `--keep-phrase-synth`.
  - `vb_listen.py`: one line, `SYNTH` is `spfy_synth.exe` here and `spfy_synth` there.
  - `vb_demandmap.py`: docstring only; this copy carries an Obsidian wikilink the other dropped.

## Dead parts

Everything not listed above. In particular:

- `voicebuild/vb_vinpatch.py`, `vb_trees_apply.py`, `vb_f0tr_apply.py` and `vb_durtexpand.py` import
  `reveng/build_voice_pipeline.py`, which was removed on 2026-12-05; they no longer import. The old module is in git
  history (`git show 0ff49d45:reveng/build_voice_pipeline.py`). Several other `voicebuild` comments still name it.
- `voicebuild/vb_hash_pack.c`, `vb_hash_cost.c`, `build_hash_pack.sh` and `build_hash_pack.bat` are superseded by
  `spfy/src/usel/hash_build.c`, `spfy_hash_pack` and `spfy_vb_hashgen` (`vb_hash_pack.c` has the ghost-cell bug
  described in `SPEC_S4_hash.md`).
- The RVC, Qwen and StyleTTS2 corpus tools (`voicebuild/vb_rvc*`, `vb_st2*`, `st2_pod_setup.sh`,
  `batch/*qwen*`, `batch/st2_prune.py`).
- Most scripts hard-code `/home/wags` or `/home/wags/ctmp` paths, and many name Windows `.exe` builds or a Wine
  RealSpeak install that no longer exists.

## Local-only material

- `reveng/spfy4/data/` and `tools/spfy2/` are gitignored and exist only on the machine that made them.
  `tools/wayback/README.md` lists what in `data/` cannot be regenerated.
- The tools mention notes that were never committed: the numbered notes `01_corpus.md` to `19_join_sweep.md`,
  `RESUME.md`, `KEY.md` and `PLAN_PROSODY_STAGE.md`. Some are reports the tools themselves write (for example
  `phrase_freq.py` writes `01_corpus.md`, the `*_listen.py` tools write `KEY.md`); the rest are gone.
- `tools/requirements.txt` lists what the live tools need; the speechify venv has all of it.
