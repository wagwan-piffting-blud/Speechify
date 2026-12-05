# MikeCraig build tools

Everything needed to rebuild `en-US/mikecraig/` from AT&T Mike's recordings and labels, and the reasons each step is the way it is. For what MikeCraig is and how close he comes to Craig, see [../README.md](../README.md).

```sh
./rebuild.sh                     # every stage into /home/wags/ctmp/mikecraig/work, about 2 minutes
```

It ends by comparing all four shipped files with the ones in `en-US/mikecraig/`:

```text
  identical  mikecraig.vin
  identical  mikecraig8.vdb
  identical  mikecraig16.vdb
  identical  mikecraig.vcf
rebuild matches en-US/mikecraig byte for byte
```

Verified 2026-11-23 on Debian 13 from an empty work folder, with spfy built from this tree by `spfy/build_linux.sh`. To start partway, name a stage: `./rebuild.sh cut` reuses what the earlier stages left in `$WORK`. Every voice folder a stage writes is named `mikecraig`, because the tools take the voice's stem from its folder name.

The generic steps run CrysMara's tools in `../../crysmara/build_tools/`; this folder holds only what is specific to Mike and the evidence that Craig is Mike.

---

## The pipeline

```mermaid
flowchart TD
    REC["Mike's recordings<br/>CORPUS: 1,880 x 16 kHz, 5.72 h"] --> BUILD
    DAT["Mike.dat half-phone labels"] -->|"labels: dat2tg14.py"| BUILD
    BUILD["build: spfy_vb_build --own-trees<br/>447,808 units"] -->|"pcm16: vdb_pcm16.py"| PCM["PCM16 16 kHz + u-law 8 kHz banks"]
    PCM -->|"rc: MISSING_JOIN_COST = 1"| RC[rc]
    USAGE["USAGE: units played on 46,633 texts"] --> CUT
    RC --> CUT["cut: mara_cut2.py --merge-gap 50<br/>+ hash_prune.py"]
    CUT --> SHIP["en-US/mikecraig: 39.9 MB VIN, 70.0 MB VDB, 183 MB SPZ"]
```

| Stage | Tool | Output in `$WORK` |
|---|---|---|
| `labels` | `dat2tg14.py` | `tg/`: TextGrids whose phone tier is Mike's own AT&T labels |
| `build` | `spfy_vb_build` | `n6b/`: VIN (447,808 half-phone units, trees grown on Mike) and a 16 kHz u-law VDB |
| `pcm16` | `vdb_pcm16.py` | `n6b/mikecraig/`: the same entries as PCM16 16 kHz and u-law 8 kHz, cut from the source WAVs |
| `rc` | `vb_shipvcf.py` | `rc/mikecraig/`: the uncut voice with `MISSING_JOIN_COST = 1` in its VCF |
| `usage` | `mara_usage.py` | nothing by default: the recorded `data/usage_all.npz` is used. `RESCAN=1` renders a new set into `$WORK` |
| `cut` | `mara_cut2.py`, `hash_prune.py`, `vb_shipvcf.py` | `mikecraig/`: the shipped files, named MikeCraig, gender male |
| `check` | `spfy_vb_verify`, `vdb_overrun.py` | verification, and the byte comparison with `en-US/mikecraig/` |

---

## Inputs

`rebuild.sh` reads these. Each is an environment variable with this machine's default.

| Variable | Default | What it is |
|---|---|---|
| `CORPUS` | `/home/wags/ctmp/mikecraig/corpus` | 1,880 of Mike's 16 kHz recordings, each with `.txt .lab .fe .sp .f0` sidecars, plus `transcripts.json` (Parakeet and Whisper text side by side) |
| `DAT` | `/home/wags/ctmp/att14/data/en_us/Mike/Mike.dat` | Mike's AT&T 1.4 voice data: half-phone labels for all 2,080 recordings |
| `USAGE` | `data/usage_all.npz` | The units the uncut voice played on 46,633 texts, measured 2026-11-23 (2.8 MB) |
| `CLI` | `/home/wags/ctmp/spfy_build_linux32/src/cli` | spfy's Linux build: `spfy_vb_build`, `spfy_dump_voice`, `spfy_hash_pack`, `spfy_synth`, `spfy_vb_verify` |
| `PY` | `/home/wags/.venvs/speechify/bin/python` | numpy, scipy, soundfile, tqdm; `onnx-asr` for the corpus transcripts; torch with CUDA for `craig_trace.py` |

Read from fixed paths: `en-US/crsmara/` (the build template and `vb_shipvcf.py`), `en-US/crysmara/build_tools/` (the generic steps), the CRS archive's read-only `corpus.db` (usage-scan texts), and Donna's Wayback texts in `/mnt/d/__crs/wayback_by_speaker/donna`.

`SOURCE_DATE_EPOCH=1795435200` (2026-11-23, noon UTC) pins the build date in every container's RIFF `LIST/INFO ICRD` field; it is the only byte that differs between two builds otherwise. `rebuild.sh` sets it.

### How the recorded inputs were made

| Input | Made by | Why it is recorded rather than re-run |
|---|---|---|
| `CORPUS` | `mk_corpus14.py OUT --step all` | Copies AT&T's extracted `rec14` recordings (`/home/wags/Documents/ATTTomMara/voices/rec14/mike`) whose Whisper transcript is within 0.2 phone distance, minus the `spell` set; transcribes them with Parakeet TDT 0.6b v2 (`--step tx`); then writes the front-end sidecars (`fe`, `lab`, `sp`, `f0`). ASR output is not bit-stable across machines, and the sidecars depend on the front end of the day. |
| `USAGE` | `RESCAN=1 ./rebuild.sh` (`mara_usage.py` on `rc/mikecraig`) | A measurement of the 2026-11-23 engine. A later engine may play a few different units, which would change the cut. |

---

## Why each step is the way it is

**AT&T's labels, not forced alignment.** Unit boundaries are where AT&T cut Mike, the same policy as CrysMara. Two checks back it:
- `att_dat14.py` reads any 1.4 `.dat` from its own feature table. On `Crystal.dat` it returns exactly what CrysMara's reader returns, and `dat2tg14.py` reproduces CrysMara's 2,365 TextGrids. Mike's file needs it: his units are 36 bytes with a 32-bit `after` field, where Crystal's are 32.
- Against the extracted audio, Mike's labels sit within about 4 ms of where Crystal's sit against hers (the onset of /s/ and /sh/ after a pause, 497 cases against 751), so there is no extraction offset to correct.

**Which recordings.** Craig's own audio decided it. Traced into Mike's recordings, Craig plays from the news-prose sets (`pc1`–`pc7`, `wsj`) about 85% of the time, from `tel1` (telephone numbers) 1.5%, and never from `spell`. So `spell` is dropped and `tel1` kept; CrysMara dropped both kinds for Crystal.

**Parakeet transcripts.** As for CrysMara. They differ from Whisper's on 1,098 of 1,880 files, mostly punctuation and spelling. The text only shapes each recording's word and syllable features; phone timing comes from the labels.

**CRS Mara as the template.** It gives the v100008 unit layout (30-byte records) that `mara_cut2.py` handles, and the cost weights CrysMara already matches Speechify 3.0.5 with. Tom-lineage templates (CRS Tom, now deleted, was one) write v100006, which the cut tool does not handle. The VCF's `name` and `gender` are set at the end (`--set name=MikeCraig --set gender=male`); SAPI registers him as male from it.

**Trees grown on Mike** (`--own-trees`). There are about 2.4 minutes of Craig, too little to grow trees on. Speechify 2.0's Craig prosody was SpeechWorks' own model, most likely trained on these same recordings, so Mike's reading is the closest available source. The builder grew a 10,684-node duration tree and a 233-node pitch tree.

**No `--level-target`.** AT&T levelled Mike's recordings already: every set sits at -15.6 dBFS, and the spread across recordings is 0.7 dB (p5 to p95). `vdb_pcm16.py` also replaces the builder's audio with the source samples, which would discard a level pass anyway.

**The other builder flags** are CrysMara's: `--rvc-policy equal --syn-anchors both` (otherwise any non-Wayback stem counts as synthetic and is pushed down), `--dur-floor-pct 10 --dur-ceil-pct 99`, `--f0 calibrated`, `--k-best 16 --prsl-backoff 12 --prsl-gate bigram`. F0 tracking for the corpus searches 50 to 300 Hz: Mike's median is 113 Hz, p1 57 Hz, p99 246 Hz.

**`--merge-gap 50` on the cut.** Speechify 3.0.5 reads a unit's VDB entry number as a signed 16-bit value. The plain cut made 35,985 entries; units in entries past 32,767 got negative numbers, and the engine logged `Internal error, invalid feature index | feature=filename | index=-29918 | num_cats=35985` and rendered nothing. Merging kept spans less than 50 ms apart in one recording gives 30,595 entries for 0.04 h more audio. 25 ms gives 33,597, which is still over.

---

## Gates

`rebuild.sh check` runs the first two.

```sh
CLI=/home/wags/ctmp/spfy_build_linux32/src/cli; PY=/home/wags/.venvs/speechify/bin/python; V=..; C=../../crysmara/build_tools
$CLI/spfy_vb_verify --vin $V/mikecraig.vin --vdb $V/mikecraig8.vdb --expect-clean     # 46 passed, 0 failed, 1 warning
$PY $C/vdb_overrun.py $V/mikecraig.vin $V/mikecraig8.vdb                              # no unit reads past its audio
$PY $C/spz_test.py $V/mikecraig16.vdb --n 20                                          # SPZ round trip
```

The verifier's one warning is known: no `--ref-vin` was given, so its field census asserts nothing. `spz_test.py` reads the bank's `data` chunk as PCM16, so on an SPZ file it codes the SPZ bytes as samples and passes without decoding the bank; it tests the coder, not `mikecraig16.vdb` ([CrysMara's build tools](../../crysmara/build_tools/README.md#spz-the-16-khz-bank)).

Byte parity with Speechify 3.0.5 is checked from the repository root, with the vendor server under wine:

```sh
SPFY_SYNTH_EXE=/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth \
    /home/wags/.venvs/speechify/bin/python spfy/test/oracle/master_spfy_parity.py --voice mikecraig --audio-only   # 220/221
/home/wags/.venvs/speechify/bin/python spfy/test/oracle/vendor_tie_ab.py mikecraig --n 300 "now="              # 295/300
```

CrysMara's 2026-11-23 build got 296 of the same 300 cue texts, so the misses are spfy's.

---

## Craig provenance

`craig_trace.py` is the evidence that Craig is Mike. It turns a corpus into log-mel frames (8 kHz, 5 ms hop), matches every 100 ms of a clip against every corpus position on the GPU by Pearson correlation, and counts the clip's speech that falls in runs: consecutive windows whose best matches advance through one recording in step with the clip.

```sh
R=/home/wags/Documents/ATTTomMara/voices/rec14
$PY craig_trace.py hay $R/mike /home/wags/ctmp/craig_trace/mike.npz          # 5.89 h, about a minute
$PY craig_trace.py hay $R/crystal /home/wags/ctmp/craig_trace/crystal.npz
$PY craig_trace.py match out.json /home/wags/ctmp/craig_trace/mike.npz /home/wags/ctmp/craig_trace/crystal.npz -- \
    "/mnt/i/easystore1/!Sort/malecwf.wav" "/mnt/i/easystore1/!Sort/malehwr.wav" "/mnt/i/easystore1/!Sort/malesvr.wav" \
    "/mnt/d/__crs/!!GOLDEN_EXAMPLES!!/ORIGINALS/MARA.wav" "/mnt/d/__crs/!!GOLDEN_EXAMPLES!!/ORIGINALS/TOM.wav"
```

A clip can also be `cue:<id>`, a `corpus.db` cue decoded from its broadcast. ../README.md has the results.

`craig_agree.py` renders each Craig clip's text with MikeCraig, traces both, and reports how much of Craig's recording time MikeCraig plays too, with a different text's render as the control. `--voice` measures any native voice the same way:

```sh
T=/home/wags/ctmp/mikecraig/craig_text      # malecwf.txt = CRAIG.txt, malehwr.txt = MARA.txt, malesvr.txt
$PY craig_agree.py /home/wags/ctmp/craig_trace/mike.npz /home/wags/ctmp/mikecraig/agree \
    "/mnt/i/easystore1/!Sort/malecwf.wav=$T/malecwf.txt" "/mnt/i/easystore1/!Sort/malehwr.wav=$T/malehwr.txt" \
    "/mnt/i/easystore1/!Sort/malesvr.wav=$T/malesvr.txt"                     # 11.8%, control 0.7%
```

---

## What is in this folder

| File | What it is |
|---|---|
| `rebuild.sh` | The whole build and its check |
| `att_dat14.py` | AT&T 1.4 `.dat` reader for any voice |
| `dat2tg14.py` | Phone TextGrids from a 1.4 `.dat` (same rules as CrysMara's `dat2tg.py`) |
| `mk_corpus14.py` | How `CORPUS` was made |
| `craig_trace.py` | Traces clips into a recording corpus: the Craig = Mike evidence |
| `craig_agree.py` | How much of a target voice's recording time a native voice plays for the same text |
| `data/usage_all.npz` | The recorded usage set |

---

## Paths

Every path here is this machine's (Debian 13). The work folders and the corpus live under `/home/wags/ctmp/mikecraig`; the tracer's haystacks under `/home/wags/ctmp/craig_trace`. AT&T's voice data is under `/home/wags/ctmp/att14`, and the extracted recordings in the ATTTomMara repository.
