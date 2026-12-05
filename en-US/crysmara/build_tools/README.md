# CrysMara build tools

CrysMara's build recipe, and the reasons each step is the way it is. For what CrysMara is and how she sounds, see [../README.md](../README.md).

This folder is also **shared infrastructure**. The SPZ coder (`spz.py`), the VDB reader and writer (`skin_bake.py`, `mara_cut2.py`'s `write_vdb`) and the cut tool (`mara_cut2.py`) are imported by `reveng/voice_cloning/tombwe/build_vdb_8k.py`, which makes the model-expanded 16 kHz banks, by the TomNOAA and CrysMara scripts in `reveng/s215/`, and by `../../mikecraig/build_tools/rebuild.sh`.

```sh
./rebuild.sh                     # every stage into /home/wags/ctmp/crysmara_rebuild, about 3 minutes
```

**`rebuild.sh` reproduces the 2026-11-23 base build, not the shipped voice.** The shipped files are that build re-cut on 2026-12-01 and patched on 2026-12-04, plus a Speechify 2 model and phrase rules made in `reveng/s215/` ([../README.md](../README.md#how-she-was-built)). The script ends by comparing six files with the ones in `en-US/crysmara/`. On 2026-11-23 all six were identical:

```text
  identical  crysmara.vin
  identical  crysmara8.vdb
  identical  crysmara16.vdb
  identical  crysmara.vcf
  identical  crysmara.s2m
  identical  crysmara.s2x
rebuild matches en-US/crysmara byte for byte
```

Against today's folder, `crysmara.vin`, `crysmara8.vdb` and `crysmara16.vdb` come out DIFFERENT, as expected: the base build keeps 148,619 units with audio in 27,510 entries and writes a lossless SPZ1 bank, the shipped voice 163,806 units in 30,094 entries with an SPZ2 bank. `crysmara.s215` and `crysmara.s2r` are not made here.

Verified 2026-11-23 on Debian 13, with spfy built from this tree by `spfy/build_linux.sh`. To start partway, name a stage: `./rebuild.sh cut` reuses what the earlier stages left in `$WORK`. Two variables are for experiments: `LAST=STAGE` stops after that stage, and `VB_EXTRA` adds options to the corpus build's `spfy_vb_build` command (for example `VB_EXTRA="--er-giveback"`). Every voice folder a stage writes is named `crysmara`, because the tools take the voice's stem from its folder name.

---

## The pipeline

```mermaid
flowchart TD
    REC["Crystal's recordings<br/>CORPUS: 2,365 x 16 kHz, 5.45 h"] --> BUILD
    DAT["Crystal.dat half-phone labels<br/>+ MFA words tier"] -->|"labels: dat2tg.py"| BUILD
    BUILD["build: spfy_vb_build<br/>390,524 units"] -->|"pcm16: vdb_pcm16.py"| PCM["PCM16 16 kHz + u-law 8 kHz banks"]
    PCM -->|"trees: CRS Mara's f0tr/durt"| N6C[n6c]
    DONNA["Donna's broadcasts<br/>DONNA_TRAIN: 146 clips"] -->|"donna: spfy_vb_build --own-trees"| DWB[dwb trees]
    N6C -->|"prosody: Donna's f0tr/durt"| T2A[t2a]
    DWB --> T2A
    N6C -->|"map: n6_map.py"| MAP["Crystal.dat unit -> uid"]
    T2A -->|"prsl: n6_prsl.py"| TF["TF: preselection taught by AT&T Mara + Donna"]
    MAP --> TF
    TEACH["TEACHER: AT&T Mara traces"] --> TF
    TF -->|"rc: mara_rc.py + pin and steer tables"| RC["rc: 868 MB release candidate"]
    RC -->|"cut: mara_cut2.py + hash_prune.py"| SHIP["2026-11-23 base build: 94.96 MB + 152 MB SPZ"]
    USAGE["USAGE: units played on 46,633 texts"] --> SHIP
```

| Stage | Tool | Output in `$WORK` |
|---|---|---|
| `labels` | `dat2tg.py` | `tg/`: TextGrids whose phone tier is Crystal's own AT&T labels |
| `build` | `spfy_vb_build` | `n6b/`: VIN (390,524 half-phone units) and a 16 kHz u-law VDB |
| `pcm16` | `vdb_pcm16.py` | `n6b/crysmara/`: the same entries as PCM16 16 kHz and u-law 8 kHz, cut from the source WAVs |
| `trees` | `vin_transplant.py` | `n6c/crysmara/`: CRS Mara's pitch and duration trees |
| `donna` | `spfy_vb_build --own-trees` | `dwb/`: pitch and duration trees grown on Donna's broadcasts |
| `prosody` | `vin_transplant.py` | `t2a/crysmara/`: n6c with Donna's trees |
| `map` | `n6_map.py` | `n6c_map.json`: each Crystal.dat unit's uid in this voice |
| `prsl` | `n6_prsl.py` | `tf/crysmara/`: preselection lists rewritten from AT&T Mara's and Donna's picks |
| `rc` | `mara_rc.py` | `rc/crysmara/`: the uncut release candidate with the VCF key, pin and steer tables |
| `cut` | `mara_cut2.py`, `hash_prune.py`, `vb_shipvcf.py` | `crysmara/`: the shipped files |
| `check` | `spfy_vb_verify`, `vdb_overrun.py` | verification, and the byte comparison with `en-US/crysmara/` |

---

## Inputs

`rebuild.sh` reads these. Each is an environment variable with this machine's default.

| Variable | Default | What it is |
|---|---|---|
| `CORPUS` | `/home/wags/ctmp/mara16/corpus_pk` | 2,365 of Crystal's 16 kHz recordings, each with `.txt .lab .fe .sp .f0` sidecars |
| `MFA_TG` | `/home/wags/ctmp/mara16/tg` | MFA 3.3.9 TextGrids of that corpus; only their words tier is used |
| `DONNA_TRAIN` | `/home/wags/ctmp/mara_native/dwb_train` | Donna's 146 training broadcasts (even stems), 8 kHz, with sidecars and TextGrids |
| `TEACHER` | `data/att_trace.json` | The Crystal units AT&T Mara played for 3,000 Donna cue texts (11 MB) |
| `USAGE` | `data/usage_all.npz` | The units the release candidate played on 46,633 texts, as measured on 2026-11-07 (2.4 MB) |
| `CLI` | `/home/wags/ctmp/spfy_build_linux32/src/cli` | spfy's Linux build: `spfy_vb_build`, `spfy_dump_voice`, `spfy_hash_pack`, `spfy_synth`, `spfy_vb_verify` |
| `PY` | `/home/wags/.venvs/speechify/bin/python` | numpy, scipy, soundfile, tqdm |

Read from fixed paths:
- **This repository.** `en-US/crsmara/` is the build template and CRS Mara's trees; `en-US/crysmara/crysmara.s2m` and `.s2x` are the ear-approved pin and steer tables. The engine no longer reads them beside the voice, but the `rc` stage still builds from them.
- **The ATTTomMara repository** (`/home/wags/Documents/ATTTomMara`). It provides `lib/att_dat.py`, the parser for AT&T's unit files, and `voices/data51_mara_bundle/en_us/Mara/Mara.dat`, Crystal's half-phone labels (identical timing to AT&T 1.4's `Crystal.dat`, read from `/home/wags/ctmp/att14`). It also holds `work/results/donna_units.json`, Donna's unit trace on the Wayback clips. `att_env.py` sets the Linux locations ATTTomMara's path module reads.
- **The CRS archive** (`/mnt/d/__crs`). Donna's Wayback broadcasts are in `wayback_by_speaker/donna`, and the read-only `corpus.db` supplies cue texts.

Two settings make the rebuild exact. `rebuild.sh` sets both:
- `SOURCE_DATE_EPOCH=1793620800` (2026-11-02). Each container carries its build date in a RIFF `LIST/INFO ICRD` field, and that is the only byte that differs between two builds of the same corpus. `spfy_vb_build` honours this variable.
- `SPFY_FE_INLINE_PAU_LEGACY=1`, but only for the `prsl` renders. Those renders read slot keys from spfy's front end. On 2026-11-21 the front end began pausing between digit groups, which changes the slots of a few training texts. That ran 15 days after these lists were built.

### How the recorded inputs were made

These steps were run once, before the tools moved to Linux. Their outputs are the inputs above.

| Input | Made by | Why it is recorded rather than re-run |
|---|---|---|
| `CORPUS` | `mk_corpus16.py`, then `parakeet_tx.py` and `retext_corpus.py` | Takes AT&T's `rec14` Crystal recordings and keeps those whose ASR phone distance to their text is 0.2 or less. Drops narrow-domain sets (rhyme tests, digits, spelling). Parakeet TDT 0.6b v2 transcripts replaced the Whisper ones. ASR output is not bit-stable across machines. |
| `MFA_TG` | `mk_align8.py`, then MFA 3.3.9 (`english_us_arpa`) | MFA is not installed on this machine. Only the words tier is used; phone timing comes from Crystal.dat. |
| `DONNA_TRAIN` | `donna_train_dir.py` | A copy of the even-stem Wayback clips. The odd stems stay held out for scoring. |
| `TEACHER` | `att_trace_texts.py` | Needs AT&T Natural Voices 5.1 and a Frida hook on it. |
| `USAGE` | `mara_usage.py` on the release candidate | A measurement of the 2026-11-07 engine. Today's engine, even with its revert switches, finds 5 more units in the first 5,000 texts, which would change the cut. |
| `crysmara.s2m` | `mara_rb_to_s2m.py`, `s2m_merge.py`, ear rounds | AT&T Mara's approved fixes (`rulebook/mara_units.json`) mapped through `n6_map.py`, plus three 2026-11-07 ear-round rows (clear, dew point), plus 26 rows from a second port on 2026-11-12. The 147 rows were approved by ear, so the table is an input. |
| `crysmara.s2x` | ear-approved | Two "thunderstorms" steers, picked by ear on 2026-11-07. |

---

## Why each step is the way it is

**Crystal's recordings.** Donna's broadcast "cloudy" is two of Crystal's recordings spliced in the /d/. See [../README.md](../README.md#why-crystals-recordings).

**AT&T's labels, not forced alignment.** `dat2tg.py` turns Crystal.dat's half-phone labels into the TextGrid phone tier, so every unit boundary sits where AT&T cut it. AT&T's units are what Donna and AT&T Mara are traced against, so the map from Crystal.dat unit to CrysMara uid needs the same boundaries.

**CRS Mara as the template** (`--template-vin en-US/crsmara/crsmara.vin`). It provides the container layout (v8 units, 30-byte records, like Jill), the en-US phone set and the VCF. CRS Mara is itself a Mara build, so its cost weights are a closer start than Tom's or Jill's.

**Builder flags.**
- `--donor-trees` keeps the template's tree topology; the `trees` and `prosody` stages then swap in different leaves.
- `--rvc-policy equal --syn-anchors both`: without these, the builder treats any recording that is not a Wayback stem as synthetic and pushes it down.
- `--dur-floor-pct 10 --dur-ceil-pct 99` withholds units with outlying durations from preselection.
- `--f0 calibrated` stores pitch as `0.0964 x Hz + 111.98`, the vendor's measured transfer.
- `--k-best 16 --prsl-backoff 12 --prsl-gate bigram` set the join-table and preselection fallback widths.

**PCM16 cut from the source.** The builder writes u-law. `vdb_pcm16.py` finds every builder split in its source WAV by cross-correlation (7,182 of 7,183 matched; the one miss keeps decoded u-law). It writes the recording's own 16-bit samples, plus an 8 kHz u-law bank resampled from them.
- Tom's `tom16.vdb` and `tom8.vdb` serve only as chunk-order templates. The fmt is written outright, and the RIFF `LIST` (copyright and `ICRD` build date) comes from the builder's own output, so neither bank credits SpeechWorks or carries Tom's 2003 date. Before 2026-11-23 both banks carried Tom's `LIST`. Rebuilt with the builder's, only that chunk changed: indx and data are identical, and renders are identical in spfy and against Speechify 3.0.5.

**Two tree transplants.** The `trees` stage swaps in CRS Mara's trees, which were grown on StyleTTS2 renders trained on Donna. The `prosody` stage then swaps in trees grown on Donna's own broadcasts. Both copy the `f0tr` and `durt` chunks only, with `--keep-f0`, so the units' stored pitch bytes stay as built. The Donna build forces the same pitch transfer (`--f0-slope 0.0964 --f0-offset 111.98`), so a tree's byte targets mean the same Hz in both voices. Donna's median pitch is 168 Hz; the Crystal corpus's is 187 Hz.

**Preselection taught by AT&T Mara.** `n6_prsl.py --mode front --min 2 --dur-guard 1.0 --teacher … --donna-weight 3` puts the units AT&T Mara and Donna actually played at the front of each context's candidate list.
- The inputs are 313,486 AT&T observations and 325,459 of Donna's, Donna's weighted 3 to 1.
- 13,187 of 112,216 groups change.
- `--dur-guard` keeps a context's stock units behind Donna's when hers are phrase-final lengthened ones.
- Against the alternatives, this arm ("TF") won by ear on 2026-11-06 ("TF, clear winner"). On held-out broadcasts, word-boundary pitch jumps over 3 semitones fell to 2.8% (Donna 4.1%); scan word-boundary jumps fell from 9.5% to 7.4%.

**Pins only where an ear approved them.** Pins learned automatically from Donna were tried and dropped on 2026-11-02: the pitch variance between words went up. The `.s2m` table holds hand-approved rows only.

**`MISSING_JOIN_COST = 1.0` in the VCF** (`mara_rc.py --miss 1`). Of the run-time join levers it measured best: unit-pair joins 46% to 37%, same-unit agreement with Donna 24.5% to 27.9%. `JOIN_COST_WEIGHT` is inert at synthesis time; the builder bakes raw costs into the hash.

**The size cut** (`mara_cut2.py`). Each voice file has to sit near 100 MB, and the uncut voice is 868 MB.
- **What is kept:** every unit the release candidate played on 46,633 texts, plus every pinned or steered uid, uid 0 and the last uid. That is 148,619 of 390,524 units (38.1%).
  - The texts are Donna's cue texts minus the scan's 2,000 held-out ones, every Tom cue, the 146 training clips' texts, and number, time and wind sweeps.
- **Per-context candidate caps were measured and rejected.** On 500 held-out sentences, a cap of 10 raised word-boundary jumps from 7.5% to 8.7%; a cap of 3 raised them to 11.8%.
- **The cut is physical and vendor-shaped.** Each kept span becomes its own VDB entry `<recording>~c<j>`, the way SpeechWorks cut its own recordings. A span runs 11 ms before a unit and 21 ms after it. The engine reads one 10 ms WSOLA window before a unit and up to two after; the extra millisecond on each side is margin.
  - Speechify 3.0.5 reads an entry number as a signed 16-bit value, so a voice must stay at or under 32,767 entries; past that it renders nothing. The base build has 27,510, the shipped voice 30,094. `--merge-gap MS` (default 0) puts kept spans less than MS apart into one entry; MikeCraig needs 50.
- **Cut units keep their uids** and get 1 ms at the end of their predecessor's entry.
  - SWIttsUSel batches contiguous units into one WSOLA read when the next unit is `next_of(prev)` (FUN_08e92450). `next_of` (FUN_08e917a0) is `uid+1` within one recording, and otherwise the trailing pause pair.
  - A cut unit parked anywhere else makes its predecessor look recording-final. The 2003 engine then reads past the entry's end and loses the utterance ("File end is beyond the speech DB end"), or truncates it silently.
  - Parked in the predecessor's entry, `next_of` is the cut unit, which no path contains, so the batch ends where it should.
- **The join hash is pruned, not rebuilt** (`hash_prune.py`). Rebuilding it on the cut voice changes the k-best domain: 0 of 60 test texts rendered the same, and 36,535 units lacked edge-frame audio. Pruning keeps every surviving pair's cost bit-identical and repacks 1,387,353 pairs at 80.9% fill.
  - It keeps the vendor invariant `n_cells >= max(rows) + n_rows`, because SWIttsUSel reads a cell before it checks the key.
- **What the cut cost.** On 2,000 held-out sentences, the uncut and cut voices had the same rate of pitch and energy flags, and clean sentences went from 47% to 48% ([../README.md](../README.md#how-she-was-built)).

**The name.** `vb_shipvcf.py --set name=CrysMara`: the VCF said "Jill", inherited from the template. Renders are identical either way.

---

## SPZ: the 16 kHz bank

`crysmara16.vdb` is the cut voice's 16 kHz audio in **SPZ**, this project's coder. spfy reads it; Speechify 3.0.5 does not. SPZ has two versions:

- **SPZ1** is lossless. The base build writes it (`mara_cut2.py` by default), and so do the model-expanded banks (`tom16.vdb`, `tomnoaa16.vdb`, `jill16.vdb`, `javier16.vdb`) and `mikecraig16.vdb`.
- **SPZ2** is near-lossless: residuals are quantized in a closed loop with a step `qstep` (1 to 64), so every sample decodes within ±qstep/2 of the original. The shipped `crysmara16.vdb` is SPZ2 at qstep 12, 111 MB. `mara_cut2.py --spz-qstep N` writes it.

The reasoning below was for the lossless base build (2026-11-14).

**Why SPZ:**
- Lossless 16 kHz was the goal, because Crystal's recordings are real 16 kHz audio. Tom's `tom16.vdb` gets its top band from a bandwidth-extension model trained on Tom's own voice; this one is recorded all the way up.
- Plain PCM16 for the kept spans would be about 245 MB. SPZ is 152 MB, 61–64% of PCM16, and beat libFLAC on these entries.
- A 16 kHz u-law bank (`mara_cut2.py --ulaw16`, 119 MB) plays in the 2003 engine, but it is lossy: 37.7 dB SNR against the lossless audio.
- On 2026-11-14 the choice was SPZ for both Tom and CrysMara: "We lose bare Speechify, but… 2003 software, so it's fine." The 8 kHz bank stays in SpeechWorks' format, so the original engine still plays her.

**Format.** The container is the VDB's usual XOR-0xCE RIFF.
- **`fmt `:** tag **0x535A**, 16 kHz, 16-bit mono. Every other field is as for PCM16, so code that only reads the rate still works.
- **`indx`:** each entry's byte offset as if the data were PCM16, so offsets and durations mean what they always meant.
- **`data`:** the bytes `SPZ1`, a u32 entry count, a u32 total, then a table of (u32 offset, u32 length), then one blob per entry. SPZ2 is the same with the bytes `SPZ2` and a u32 `qstep` after the total.
- **Entry blob** (`spz.py`):
    - A u32 sample count, then a u16 span count and that many (u32 start, u32 length) pairs. Samples outside the spans decode as zeros.
    - Then a u32 bit count and the packed bits, MSB first.
    - Each span is coded in blocks of 256 samples. Every block has a 2-bit fixed-predictor order (0–3, FLAC's fixed predictors) and a 4-bit Rice parameter, followed by the Rice-coded zigzag residuals.
    - A Rice quotient of 32 or more is an escape: 32 ones, a 0, then the zigzag value in 21 raw bits.
    - Predictor history runs on across blocks and restarts at zero at each span start.
    - In SPZ2 each decoded residual is multiplied by `qstep` before the prediction is added, and the result is clamped to 16 bits.
- **Decoder:** `spfy/src/voice/vdb_loader.c` (`spz_open`, `spz_decode`). It accepts SPZ1 and SPZ2 with a qstep of 1 to 64, decodes each entry on first use and caches it.

**Tools:**
- `spz.py` is the encoder and reference decoder.
- `mara_cut2.py` writes `<stem>16.vdb` in SPZ directly (SPZ2 with `--spz-qstep N`, N > 1).
- `vdb_to_spz.py IN16.vdb OUT.vdb` converts any PCM16 VDB (used for `tom16.vdb`). It decodes every entry back and compares before writing anything.
- `spz_test.py VDB16 [--qstep N]` round-trips random entries and span subsets through the coder. It reads its input's `data` chunk as PCM16, so it tests the coder on a PCM16 bank only: given an SPZ file, it codes the SPZ bytes as if they were samples and passes without decoding the bank.
- `vdb_fmt.py` prints a VDB's `fmt`.

---

## Gates

`rebuild.sh check` runs the first two.

```sh
CLI=/home/wags/ctmp/spfy_build_linux32/src/cli; PY=/home/wags/.venvs/speechify/bin/python; V=../
$CLI/spfy_vb_verify --vin $V/crysmara.vin --vdb $V/crysmara8.vdb --expect-clean     # 46 passed, 0 failed, 1 warning
$PY vdb_overrun.py $V/crysmara.vin $V/crysmara8.vdb                                 # no unit reads past its audio
$PY s2m_verify.py $V ../crysmara.s2m --all                                          # every pin row plays
$PY spz_test.py $V/crysmara16.vdb --n 20                                            # SPZ round trip
$PY n6_scan.py $V /home/wags/ctmp/scan_out --n 2000 --env SPFY_2_MODE=1             # held-out outlier scan
$PY n6_score.py $V /home/wags/ctmp/crysmara_rebuild/n6c_map.json /home/wags/ctmp/score_out --env SPFY_2_MODE=1
$PY n6_edge.py /home/wags/ctmp/score_out                                            # ship bar: >3 st jumps vs Donna
```

The verifier's one warning is known: no `--ref-vin` was given, so its field census asserts nothing.

Three of these gates no longer measure what they did when the ship bar was set, if they are pointed at the shipped folder:
- `s2m_verify.py` renders with `SPFY_2_MODE=1` and the pin table. With `crysmara.s215` beside the VIN the model speaks and the engine ignores pin tables, so the check only means something on a folder without the model, such as the rebuild's `$WORK/crysmara`.
- `spz_test.py` does not decode the shipped SPZ bank (see [SPZ](#spz-the-16-khz-bank)). It is a known limit, not fixed here.
- `n6_scan.py` and `n6_score.py` with `--env SPFY_2_MODE=1` measure the Speechify 2 model, not the pins the 2026-11-07 ship bar was set on.

Byte parity with Speechify 3.0.5 is checked from the repository root, with the vendor server under wine. Expect 60/60:

```sh
python3 bin/server_ctl.py use crysmara
/home/wags/.venvs/speechify/bin/python spfy/test/oracle/vendor_tie_ab.py crysmara --n 60 "now="
python3 bin/server_ctl.py use tom && python3 bin/server_ctl.py stop
```

---

## What is in this folder

| File | Role |
|---|---|
| `rebuild.sh` | Runs every stage and checks the result |
| `data/att_trace.json`, `data/usage_all.npz` | The recorded `TEACHER` and `USAGE` inputs |
| `dat2tg.py` | Crystal.dat half-phone labels to TextGrids |
| `vdb_pcm16.py` | Builder u-law to PCM16 16 kHz and u-law 8 kHz, from the source WAVs |
| `vin_transplant.py` | Copies chosen VIN chunks (here `f0tr`, `durt`) from a donor VIN |
| `n6_map.py` | Crystal.dat unit to CrysMara uid |
| `n6_prsl.py` | Preselection taught by Donna and, with `--teacher`, by AT&T Mara |
| `mara_rc.py` | Release candidate: copies, VCF key, tables, `.s2m-enable` |
| `mara_cut2.py` | The physical cut; writes the 8 kHz u-law and 16 kHz SPZ banks |
| `hash_prune.py` | Prunes and repacks the join hash for the kept units |
| `spz.py`, `vdb_to_spz.py`, `spz_test.py`, `vdb_fmt.py` | SPZ coder, converter, round-trip test, `fmt` dump |
| `mk_corpus16.py`, `parakeet_tx.py`, `retext_corpus.py`, `mk_align8.py` | How `CORPUS` and `MFA_TG` were made |
| `donna_train_dir.py`, `att_trace_texts.py`, `mara_usage.py` | How `DONNA_TRAIN`, `TEACHER` and `USAGE` were made |
| `mara_rb_to_s2m.py`, `s2m_merge.py` | AT&T Mara's approved fixes to pins; table merging |
| `vdb_overrun.py`, `s2m_verify.py`, `n6_scan.py`, `n6_score.py`, `n6_edge.py` | Gates |
| `n6_agree.py`, `att_agree.py`, `att_env.py`, `mara_cut.py`, `skin_bake.py`, `skin_tile.py`, `skin_page.py` | Shared code the tools above import. `skin_bake.py` holds the VDB I/O (`vdb_parts`, `write_vdb`) that `reveng/voice_cloning/tombwe/build_vdb_8k.py` and `reveng/s215/` also import; it imports `skin_tile.py`, which needs `att_dat` from the ATTTomMara repository, so those importers need that repository too. |

The exploration tools that led here (ear pages, word-fix arms, MTCUF tracing, the abandoned "voice skin", the 16 kHz u-law trials) are archived outside the repository in `/home/wags/ctmp/crysmara_build_tools_archive_20261123/`. That is a complete snapshot of this folder from 2026-11-23, before the cleanup.

## Paths

The tools carry this machine's absolute paths as module constants: `/home/wags/Documents/Speechify`, `/home/wags/Documents/ATTTomMara`, `/home/wags/ctmp`, `/mnt/d/__crs` and the spfy build directory. `rebuild.sh` exposes its own inputs as environment variables, but a different machine also needs those constants edited.
