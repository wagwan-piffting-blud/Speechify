# History of the reverse-engineering work

What was tried, what was kept, what was dropped and why. Each entry names the commit or date where the work can be
found in git history. Current facts live in [FORMATS.md](FORMATS.md) (file formats) and [ENGINE.md](ENGINE.md) (how
the engine works); where an entry below contradicts them, they win.

Until 2026-12-05 this material was spread over `reveng/README.md`, `README_TECHNICAL.md`, `EXPERIMENTS.md` and
`DLL_ANALYSIS.md`. Their full text is still in git: `git show 0ff49d45:reveng/EXPERIMENTS.md` and so on. Experiment
numbers below ("Exp 69") refer to `EXPERIMENTS.md` at that commit.

## Background

Speechify was a unit-selection TTS engine from SpeechWorks International. ScanSoft bought SpeechWorks in 2003,
renamed itself Nuance in 2005, and Microsoft bought Nuance in 2022. Version 3.0.5 is the one this project
reimplements. The Tom voice's own `vers` chunk says `3.0.0.0alpha` and its `LIST/INFO` creation date is 2003-05-12.

## Timeline

| Dates | Commits | Work |
|---|---|---|
| 2026-03-04 | 35ab681a | Initial upload: the vendor binaries and voices |
| 2026-03-14 .. 03-21 | 20f3aa4f, 5d573c1c, 789eb512, be23dcb2, d46fe0bd, a0892f9a | AI Mara and AI Craig (Exp 1-77) |
| 2026-04-03 .. 04-05 | c3e2bafd | Ghidra pass over the three DLLs (Exp 78), AI voice updates |
| 2026-04-16 | 22f60738 | Speed fix; engine visualizer |
| 2026-04-19 | not committed | "NG" scoring decode, sessions 15-22 |
| 2026-05-15 .. 05-18 | fc4edc68, a5166954 | C engine (`spfy/src`), FE decompilation; Tom path parity 8532/8532 |
| 2026-06-30 | cfc80e30 | `reveng/spfy4/` created (gitignored): the Speechify 4 investigation |
| 2026-07-01 .. 07-21 | 135ec8cd | All five vendor voices (Exp 79-89); faster `spfy_dumpwav` |
| 2026-08-04 .. 08-11 | c019d709 | Pitch marks, DTD gate, WSOLA modification surface; Speechify 4 mode |
| 2026-08-16 .. 08-22 | dabcba3c, f8cbbd4e | Join-cost formula, provenance; C voice builder; CRS Mara, CRS Tom; hash bounds crash |
| 2026-10-20 | (cf79d82b) | CRS voices superseded by CrysMara and TomNOAA |
| 2026-11 .. 12 | cf79d82b, 0ff49d45 | Speechify 2.1.5 work in `reveng/s215`; tombwe 16 kHz banks |

## AI Mara and AI Craig (2026-03)

The original Mara and Craig voices are lost. The March work tried to make them from Tom.

### Mara from Qwen3 renders (Exp 1-66, 2026-03-14 .. 03-17)

`batch_synth_qwen3.py` (20f3aa4f) rendered Tom's prompt texts in a cloned Mara voice with Qwen3-TTS. The renders
were aligned with MFA and built into a new VIN/VDB by the `build_mara_*.py` scripts (added 20f3aa4f, deleted
5d573c1c), later merged into `reveng/build_voice_pipeline.py` (5d573c1c). About 5,900 recordings were re-rendered
overnight on 2026-03-16 (Exp 31).

Dropped because the source audio was the problem. Each render was independent, so pitch, rate and timbre changed at
every recording boundary. Many renders did not say what Tom's labels said (Exp 12 found wrong content in 52.5% of
recordings), which produced phantom phonemes, and about 1,830 recordings had no usable Mara audio at all. RVC
normalisation (Exp 67-68) fixed the transitions but not the content. The voice-skin approach below replaced this
route on 2026-03-18. None of the Qwen-built VIN/VDB files was committed.

### Steering the vendor engine with Frida and DLL patches (Exp 1-10, 55-64)

To cut Mara's recording-switch rate, the vendor engine was steered at run time: a Frida code cave in
`SWIttsUSel.dll` adding a penalty on recording switches inside the Viterbi loop (`frida_viterbi_penalty.py`),
pre-prune and post-prune penalties, `prsl` injection, prune-threshold changes, and edits to Tom's `hash` cells.
The best result on the Qwen voice was 29 recording switches on the test sentence, against 40 without hooks and a
theoretical minimum of 2.

Dropped with the Qwen voice. A voice that needs a hook attached to the server is not a voice, and several premises
of this phase turned out wrong (see "Refuted, do not retry"). Exp 11 also found that the first diagnostics read the
pre-prune best candidate instead of the Viterbi path, so experiments 1-10 measured the wrong units.

### RVC timbre transfer onto Tom (Exp 67-76, 2026-03-17 .. 03-20)

The "voice skin": decode Tom's 6,849 recordings from `tom8.vdb`, upscale them (next section), convert each one
toward the target speaker with an RVC model (Applio, ContentVec embedder), and re-encode the result as an 8 kHz
u-law VDB. The VIN stays Tom's: the committed `aimara.vin` is byte-identical to `tom.vin` in every commit that has
it, and `aicraig.vin` is from c3e2bafd on. AI Mara shipped in 5d573c1c (2026-03-18), AI Craig in a0892f9a
(2026-03-21); both were updated in c3e2bafd (2026-04-05).

RVC models tried: one trained on the Qwen renders (Exp 67); one on 5 min 18 s of real NOAA Weather Radio Mara
(Exp 70); one on about 4 minutes of direct Mara recordings only, which sounded closest (Exp 76). A Spin-v2
embedder (Exp 74) and a model trained on engine output (Exp 75) both failed. Recordings too short for the upscaler
(243 of them) were converted from the raw 8 kHz audio instead (Exp 71).

Dropped because a skin only changes timbre. The unit picks, timing and intonation are Tom's, because the VIN, the
trees and the join table are Tom's; Exp 78 traced AI Craig's "Tom's rhythm with Craig's voice" to exactly that.
Converting from 8 kHz u-law also needed an upscaler in front of RVC, or the output sounded robotic (Exp 69). The
replacements are native voices built from another speaker's own recordings: CRS Mara (2026-08), then CrysMara
(AT&T Natural Voices Crystal) and MikeCraig (AT&T Natural Voices Mike). AI Mara was removed in dabcba3c
(2026-08-21), AI Craig in cf79d82b (2026-12-01).

The scripts (`rvc_batch.py`, `audiosr_batch.py`, `find_best_training_wavs.py`, `diag_pitch.py`,
`extract_vdb_wavs.py`, `frida_viterbi_penalty.py`) and the two WAV folders lived in `reveng/voice_cloning/`.

### AudioSR and FlashSR upscales (Exp 69, 77)

AudioSR (diffusion, about 2-3 s per recording on the GPU) upscaled Tom's 8 kHz recordings to 48 kHz as RVC input;
it could not process the 243 shortest recordings. FlashSR (Exp 77, 2026-03-20) was about 22 times faster, needed a
16 kHz input, and was adopted for the final skins. Its inputs were committed as `rvc_input_flashsr/` (d46fe0bd) and
a 16 kHz intermediate as `tom_16k/` (be23dcb2), about 1 GB of WAV in total.

Both were only ever RVC front ends. The 16 kHz banks the project ships now come from
[voice_cloning/tombwe](voice_cloning/tombwe/README.md): an AP-BWE bandwidth-extension model taught by a Nuance
Vocalizer Expressive voice. It keeps the audio below 4 kHz as it is and makes every 16 kHz entry exactly twice its
8 kHz length, so the voice's `.vin` addresses the new bank unchanged. It made `tom16.vdb` (cf79d82b) and
`jill16.vdb` and `javier16.vdb` (0ff49d45).

### Post-processing patches for the skins (Exp 72-73, 78)

`patch_f0tr.py` widened the spread of the `f0tr` leaf values (Exp 73), `patch_durt.py` was planned to do the same
for `durt` (Exp 78), and `wsola_boundary_smooth.py` applied a Gaussian crossfade at unit boundaries (Exp 72). The
scripts are kept in [tools/](tools/) as history. Exp 73's explanation, that `f0tr` drives WSOLA pitch, is wrong
(see below): tree leaves only move the targets that unit selection scores against.

## Speed fix (2026-04-16, 22f60738)

The stock server took 41 s for a 200-word paragraph while doing 136 ms of work. All 231 `Sleep` calls came from
one realtime-playback throttle in `SWIttsEngine.dll`; a 7-byte patch at file offset `0x123DA` removes it
(`tools/patch_speed.py`). On 2026-07-20 (135ec8cd) the remaining 4.7 s per call was traced to client-side
`SWIttsTerm` teardown, not IPC; `bin/spfy_dumpwav` now exits fast and has a `--batch` mode. Result: 4,683 ms per
phrase down to 92 ms single-shot and 34 ms batched. Details: `bin/SPEED_FIX.md`.

## The "NG" scoring decode (2026-04-19)

An earlier reimplementation ("NG": `halfphone_target.cpp`, `vin_chunks::Unit`, `SPNG_PRUNE`) was tuned against the
vendor engine over sessions 15-22, reaching 148 of 432 matching unit ids. It was never committed. Its durable
results: the SP cost is five position-mismatch tables plus a stress term; `ccos` holds phone-context distance
tables; Tom's `sylInWordCosts` table is degenerate (every entry 0 except the `UNDEF` cost of 100); the DU line the engine prints is
logging, not a cost. The C engine in `spfy/src` (fc4edc68, 2026-05-15), built against Frida-captured traces of the
vendor engine, replaced it and matched Tom's path exactly (8532/8532) by a5166954 (2026-05-18).

## The C engine and the vendor voices (2026-05 .. 2026-07)

### Front-end decompilation (fc4edc68)

The en-US front end `SWIttsFe-en-US.dll` was decompiled into `spfy/fe-decomp` and reimplemented in `spfy/src/fe`.
The probes used along the way stay in `reveng/` as history: `fe_capture_espr_strings.py`, `fe_capture_phoneset.py`,
`fe_vtable_capture.py` (Frida, through `bin/spfy_dumpwav`), `fe_data_analyze.py` and `fe_dump_data_section.py`
(static `.data` analysis). `fe_carve_tables.py` and `fe_decode_tables.py` are not history: they generate and decode
the shipped `spfy/data/fe_tables/`. `fe_derive_phone_mapping.py` was superseded by Exp 89 and removed.

### All five vendor voices (Exp 79-89, 2026-07-01 .. 07-20, 135ec8cd)

- Exp 79: per-word ToBI marks. Accent presence changes selection; accent type and boundary tones do nothing in the
  stock back end (accent type only feeds the emphasis system, which every shipped VCF disables).
- Exp 80: all five voices use the same container. The shipped voices use three unit-record versions (`100005`
  Paulina, `100006` Tom/Felix/Javier, `100008` Jill); the half-phone class is derivable from the VIN, which
  replaced a Frida dump. Per-voice cost constants are read from each VCF instead of Tom's being hardcoded.
- Exp 81: `tom_swap` was still hardcoded and was the largest single fix for Jill. Exp 81e refuted applying
  `JOIN_COST_WEIGHT`/`JOIN_COST_OFFSET` to cache hits.
- Exp 82-86: Jill's remaining mismatches were all in the half-phone candidate prune. Three mechanisms fixed it: the
  bin-39 guard, the running-minimum early exit in the scorer, and comparing at x87 extended precision. Jill went
  from 1983 to 2113 of 2114 unit ids on the 76-phrase set, with Tom unchanged at 8532/8532.
- Exp 87: on the full 235-phrase corpus, Tom 8532/8532 and Jill 8548/8592 (99.5%).
- Exp 88-89: the front end is chosen per voice language (en-US, es-MX, fr-CA), and phone ids come from the VIN, so
  Felix, Javier and Paulina synthesize.

## Pitch marks, the DTD gate and the join-cost formula (2026-08)

- 2026-08-04 (committed c019d709): the `.pmindex`/`.pmdata` format was decoded and measured pitch marks
  (`spfy/tools/gen_pitchmarks_real.py`) beat synthesised ones. The vendor WSOLA only changes rate and volume, never
  pitch, and with no pitch-mark files it has no pitch marks at all.
- Same commit: `SWIttsConfig.dll` validates every VCF against an embedded DTD of 122 parameter names. Adding any
  other parameter (including `pmindex`, `pmdata`, `apply_target_prosody`) makes the server exit at startup.
- 2026-08-16 (dabcba3c): the join-cost computation was recovered from the edge-frames code path the runtime still
  carries, and the cache was shown to store already-weighted costs. A byte-identical `hash` cannot be rebuilt,
  because no voice ships the edge frames the costs were computed from. The Festival/Flite lineage and the vendor's
  build tooling were dated in the same pass.
- 2026-08-22 (f8cbbd4e): the vendor reads `hash` cells without a bounds check, so a voice must satisfy
  `n_cells >= max(rows) + n_rows`. Found when CRS Tom crashed the vendor engine but not spfy.

## Speechify 4 (2026-06 .. 2026-12)

The question was whether later NOAA Weather Radio audio came from a newer "Speechify 4". From 2026-06-30
(cfc80e30) `reveng/spfy4/` collected tools to compare older and newer broadcast audio, harvest Wayback Machine and
IEM corpora, decode ScanSoft RealSpeak Solo 4 voice data and reverse the front-end phoneme blob. The tree was
gitignored until cf79d82b (2026-12-01) and is now tracked except `reveng/spfy4/data`; see
[spfy4/README.md](spfy4/README.md).

On 2026-08-11 (c019d709) it produced "Speechify 4 mode": a prosody stage in spfy that imposes an F0 contour with
LP-PSOLA, using measured pitch marks (`tom8.pmindex`/`tom8.pmdata`). It is still in the engine, opt-in and off by
default (`--s4`/`-4`, `\!s4m`, `SPFY_4_MODE`; settings `SPFY4_*` in `spfy/src/cli/spfy_synth.c`). It is deprecated:
`SPEECHIFY_2_FINDINGS.md` (cf79d82b) concludes that Speechify 4 never existed, the vendor engine has no pitch
modification to imitate (above), and `CHANGES.md` calls the mode mostly pitch modification and wrong. The 2.1.5
work in `reveng/s215` replaced it.

## Python voice builder and the CRS voices (2026-08)

`reveng/spfy4/tools/voicebuild` holds a Python voice builder. In August 2026 it built CRS Mara (dabcba3c,
2026-08-21) from NOAA Weather Radio CRS recordings plus StyleTTS2 renders, and CRS Tom (f8cbbd4e, 2026-08-22). The
C builder (`spfy/src/vb`, `spfy_vb_build`, `spfy/src/usel/hash_build.c`) arrived in the same commits. Both CRS
voices were superseded on 2026-10-20: CrysMara replaces CRS Mara, and Tom with Speechify 2 mode replaces CRS Tom
(removed in cf79d82b). `en-US/crsmara` stays as the template CrysMara and MikeCraig are built from.

Voice building now lives in `en-US/<voice>/build_tools` (for example `en-US/crysmara/build_tools/rebuild.sh`) on
top of `spfy_vb_build`. A few Python modules from the old builder are still imported by those pipelines; the list
is in [spfy4/README.md](spfy4/README.md).

## Frida

Frida was used two ways. Steering the vendor engine (code caves, injected candidates, live patches, the March Mara
work) is history. Read-only tracing is not: `spfy/test/oracle/run_frida_capture.py` loads the hooks in
`viz/frida_hooks/` to capture the vendor engine's per-utterance state for the parity tests, so those hooks stay.

## Refuted, do not retry

| Claim | Where it came from | What is true |
|---|---|---|
| Join cost does not matter | Exp 65 (2026-03-17) | Refuted 2026-08-16: removing it changes 17-27% of picks, and a guessed cost is worse than none |
| `f0tr` leaves drive WSOLA pitch | Exp 73 (2026-03-20) | Refuted 2026-08-04: WSOLA changes rate and volume only; trees set selection targets |
| Cache hits get `JOIN_COST_WEIGHT * cell + JOIN_COST_OFFSET` | Exp 81e (2026-07-20) | Cells are stored already weighted; applying it dropped Tom from 100% to 93.2% |
| DU is a sixth cost | Exp 78 | DU is printed by a diagnostic logger; the costs are S, D, SP, F0 and the join |
| `hash` cannot be rebuilt, only patched | Exp 39 (2026-03-16) | `spfy/src/usel/hash_build.c` packs fresh tables; the March crashes fit the missing `n_cells` tail |
| Unit `f0_context` is overwritten by the `ccos` label at load | old README / README_TECHNICAL | The loader moves disk `+0x13` to memory `+0x12`; it is the duration-cost byte, and the `ccos` label is a separate computed byte |
| `ccos` holds 47 x 722 x 12 spectral vectors | 2026-03 notes | `ccos` holds phone-context distance tables, used by the S cost on every voice |
| The `use_edgeframes` gate is the `ckls` count | 2026-03-17 notes | The config field at `+0x94` is `GET_RID_OF_PATH_F0` |
| The hash-miss table is a duration-continuity cost | README_TECHNICAL, 2026-03-17 (Exp 66) | It is the F0-edge curve (the `hist` chunk) |
| A `hash` cell is keyed by `uid_left` | 2026-03 notes | Keyed by `uid_right`, corrected 2026-05-05 with a Frida hook |
| `MISSING_JOIN_COST` is 10000 | 2026-03 notes | 1000.0; `MISSING_F0_COST` is 5.0 |
| Tom's prune threshold is 0.95 | 2026-03 notes | `tom.vcf` sets `HALFPHONE_CAND_PRUNE_THRESH` to 0.8 |
| "hp_base anomalies" in the half-phone index | old README | `hp = labl_to_feat[pc] * 2 + (uid & 1)`; Tom's `ccos` labels have a `d/dh/dx` cycle and an `en/er` swap (Exp 80) |

## Files removed in the 2026-12-05 restructure

All are in `0ff49d45` (v2026.12.05).

| File | Added / last changed | What it was |
|---|---|---|
| `reveng/README.md` (old, 1,137 lines) | 20f3aa4f .. f8cbbd4e | Format overview, now FORMATS.md / ENGINE.md / README.md |
| `reveng/README_TECHNICAL.md` | 20f3aa4f .. cf79d82b | Format reference with session logs |
| `reveng/EXPERIMENTS.md` | 20f3aa4f .. f8cbbd4e | Experiment log, Exp 1-89 |
| `reveng/DLL_ANALYSIS.md` | 20f3aa4f .. f8cbbd4e | DLL notes |
| `reveng/build_voice_pipeline.py` | 5d573c1c | Qwen/MFA "from scratch" builder |
| `reveng/batch_synth_qwen3.py` | 20f3aa4f | Qwen3-TTS batch renders |
| `reveng/vcf_edit.py` | 20f3aa4f .. 789eb512 | Mara-era VCF patcher |
| `reveng/fe_derive_phone_mapping.py` | fc4edc68 | Phone-id mapping, superseded by Exp 89 |
| `reveng/analyze_wav.py` | 20f3aa4f | WAV plotter |
| `reveng/tom_vin_structure.json` | 20f3aa4f | Chunk-offset dump of `tom.vin` |
| `reveng/voice_cloning/rvc_batch.py` | 5d573c1c .. c3e2bafd | RVC batch conversion |
| `reveng/voice_cloning/audiosr_batch.py`, `find_best_training_wavs.py`, `diag_pitch.py`, `frida_viterbi_penalty.py` | 5d573c1c | Voice-skin tooling |
| `reveng/voice_cloning/extract_vdb_wavs.py` | a0892f9a | Tom VDB to WAV |
| `reveng/voice_cloning/tom_16k/` | be23dcb2 | 6,849 16 kHz WAVs |
| `reveng/voice_cloning/rvc_input_flashsr/` | d46fe0bd | 6,849 48 kHz FlashSR WAVs |
| `reveng/spfy4/PYTHON_ENVS.md` | cf79d82b | `pip freeze` of one desktop |
| `reveng/spfy4/fe_dir_tables.txt` | cf79d82b | Generated by `tools/fe_blob_carve.py` |
