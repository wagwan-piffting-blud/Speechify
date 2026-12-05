# How the engine works

How Speechify 3.0.5 turns a phone sequence into audio, as spfy reimplements it byte for byte.
Function addresses are in the vendor DLLs (`SWIttsUSel.dll` image base `0x08E80000`,
`SWIttsWsola.dll` around `0x08EE0000`); file and function names are spfy's. The data the engine
reads is described in [FORMATS.md](FORMATS.md); abandoned approaches are in
[HISTORY.md](HISTORY.md).

## Pipeline

| Vendor module | Role | spfy |
|---|---|---|
| `SWIttsFe-<lang>.dll` | text to phones, syllables, accents, phrasing (a separate company's toolchain, see [Build tooling](#build-tooling)) | `spfy/src/fe`, `spfy/src/fe_host` |
| `SWIttsEngine.dll` | orchestration (`ConcatTTSEngine`); utterance structures from Flite | `spfy/src/cli/spfy_synth.c`, `spfy/src/synth` |
| `SWIttsUSel.dll` | unit selection: candidates, target cost, prune, Viterbi | `spfy/src/usel`, `spfy/src/cart`, `spfy/src/cli/spfy_synth.c` |
| `SWIttsWsola.dll` | concatenation, rate and volume | `spfy/src/wsola` |
| `SWIttsEngineUtil.dll` | RIFF reader and writer, audio format conversion | `spfy/src/common`, `spfy/src/wsola/ulaw.c` |
| `SWIttsConfig.dll` | XML configuration, the embedded DTD | `spfy/src/voice/vcf_loader.c` |
| `SWIttsLex.dll` | user dictionaries | see [Lexicalizer](#lexicalizer) |

Per phrase: the front end produces half-phone targets with their context and prosodic features;
USel gives each target slot a candidate pool, scores every candidate, prunes, runs the Viterbi
search with join costs, and hands the chosen units to WSOLA, which reads their audio from the
VDB and overlap-adds it.

## Candidates

A target slot is a half-phone with its left and right neighbours, all as half-phone classes
(`feat/name` order). Its pool is the `prsl` group with key `left * 10000 + centre * 100 + right`
(FORMATS.md, `prsl`). When the exact key is missing the engine backs off:

1. drop the context on the far side of the half: a left half keeps its left neighbour and uses
   the wildcard class (one past the last name, 92 for Tom) on the right; a right half does the
   reverse;
2. drop both contexts: `(wildcard, centre, wildcard)`.

The first and last half-phone of a phrase are not preselected: each gets a pool of exactly one
unit, the recording-boundary pause (uid `n_units - 1` on every vendor voice).

Besides half-phone candidates the engine scores syllable and word candidates (anchors): runs of
consecutive units that cover a whole syllable or word, pruned with `SYL_CAND_PRUNE_*` and
`WORD_CAND_PRUNE_*`. A multi-unit candidate joins on its last unit.

spfy: the pool query and back-off ladder in `spfy/src/cli/spfy_synth.c` (search for
`spfy_prsl_context_key`); anchors in `spfy/src/usel/anchor_score.c`.

## Target cost

Scored per candidate by `FUN_08e88de0`; spfy's equivalent is the half-phone scorer in
`spfy/src/usel/anchor_score.c`. The total is the sum of the terms below. Weights come from the
VCF (FORMATS.md, "Plaintext and parameters").

### S: phone-context cost (ccos)

For the target's half-phone class (left or right half of its phone, in `ccos/labl` order) the
engine sums four ccos table entries, one per context slot (two phones before, one before, one
after, two after): the row is the target's context phone, the column the candidate's stored
`phone_ctx` byte. The sum is multiplied by `CONTEXT_COST_WEIGHT`. The tables already carry the
per-slot scales (FORMATS.md, `ccos`). On Paulina (v100005) there is no `phone_ctx`, so this term
has no per-unit input.

### D: duration cost

```
D = ((dur_code - durt_mean) * durt_var)^2 * DUR_WEIGHT
```

`dur_code` is the unit byte at disk `+0x13` (spfy: `f0_context`), `durt_mean` and `durt_var` the
leaf of the candidate phone's `durt` tree. Both are in the log-duration code, not ms.

### SP: position-mismatch matrices

Five proscost lookups, each `matrix[target value][candidate byte] * weight`:

| Term | Matrix | Candidate byte | Weight |
|---|---|---|---|
| 0 | `sylInPhraseCosts` | `+0x0C` | `PHRASE_POS_MISMATCH_COST` |
| 1 | `sylTypeCosts` | `+0x0D` | `STRESS_MISMATCH_COST` |
| 2 | `sylInWordCosts` | `+0x0E` | `SYLL_IN_WORD_MISMATCH_COST` |
| 3 | `wordInPhraseCosts` | `+0x0F` | `WORD_IN_PHRASE_MISMATCH_COST` |
| 4 | `phoneInSylCosts` | `phone_in_syl` (6 below v100007) | `PHONE_IN_SYL_MISMATCH_COST` |

Terms 2 and 3 pair the bytes with the matrices in the order the engine stores them
(`voice+0x3ac`, `voice+0x470`), which is the reverse of the VCF key names' obvious reading
(`spfy/src/voice/vcf_matrix.c`). Term 4 is live only on Jill (weight 0.3; the only VCF with the
matrix). The target-side values come from the front end; the phone-in-syllable row is
WordInitial / WordFinal / SyllFinal / SyllInitial / SyllMedial, tested in that order
(`classify_phone_in_syl` in `spfy/src/fe_host/fe_parse.c`).

### F0 cost

```
F0 = ((f0_start - f0tr_mean) * f0tr_var)^2 * ABS_F0_WEIGHT     if f0_start != 0
   = MISSING_F0_COST (5.0)                                       if f0_start == 0
```

Applied only when the target half-phone is voiced per the VCF `phones` annotations. Both the byte
and the leaf are in the log-pitch code (FORMATS.md, "Unit F0 bytes").

### Unit bias (context_cost)

```
context_cost * UNIT_BIAS_WEIGHT * 0.01
```

`context_cost` is the unit byte (0 or 100). It is a plain additive term, not a row or column of
any matrix. What `CHUNK_BIAS_WEIGHT` does is not known.

### DU is logging only

The engine's score log prints a `DU` component next to `S`, `D`, `SP`, `J` and `F0`. It comes
from the diagnostic printer `FUN_08e8d550` and does not enter the cost; the scorer is
`FUN_08e88de0`.

### CART predictions

`durt` and `f0tr` leaves are found by walking the trees (FORMATS.md, `f0tr and durt`) with
`FUN_08e87d90` (durt, per phone) and `FUN_08e87e10` (f0tr, one tree). The question types read:

| Type | Feature |
|---|---|
| 1 | syllable type (the SP term-1 target value) |
| 2 | syllable in phrase (SP term-0 target value) |
| 3, 4 | the phone two half-phones back / forward: inside a multi-unit candidate the neighbouring unit's `phone_center`, at its edges the utterance's own phone |
| 5 | word in phrase |
| 7 | always 0 (the walker clears the register before each call) |
| 8 | word-in-phrase of the phone outside the anchor, else the anchor type |
| 9 | phone in syllable |

spfy: `anchor_cart_feat` in `spfy/src/usel/anchor_score.c`. The predictions only steer
selection; nothing modifies the audio toward them (see [Rate and volume only](#rate-and-volume-only)).

Of the front end's per-word ToBI marks, only accent presence reaches the scorer (through the
syllable type); accent type and boundary tones change nothing (byte-identical audio when
flipped).

## Pruning

After scoring, `FUN_08e88830` thins each half-phone pool. Three mechanisms, all needed for
parity:

1. **Running-min early exit during scoring.** Costs start at 10000. A candidate is abandoned as
   soon as its partial sum exceeds `bound`; when one completes below `running_min`, `running_min
   = cost` and `bound = cost + HALFPHONE_CAND_PRUNE_THRESH`. The bound tightens in pool order,
   so this is a left-to-right sweep.
2. **Histogram threshold.** Each survivor goes into bin `floor((cost - best) * 40)`, clamped to
   0..39. Scanning bins k = 0..39 with a running count, the scan stops at the first k where
   `count > HALFPHONE_CAND_MAX_UNITS` (default 50) or
   `THRESH - count * HALFPHONE_CAND_PRUNE_SLOPE < (k + 1) * 0.025`. Both sides of that comparison
   are evaluated in x87 extended precision; rounding them to float flips boundary cases. The
   threshold is `best + (k + 1) * 0.025`, rounded to float once.
3. **Bin-39 guard.** If the scan stopped at bin 39 or ran off the end, nothing is dropped. With
   Tom's THRESH 0.8 the scan always stops by bin 31, so the guard never fires for him; with
   Jill's 1.0 it keeps every candidate of a sparse pool.

Survivors are sorted by cost, ties by descending uid (the engine's shell-sort swap condition),
and capped at `HALFPHONE_CAND_MAX_UNITS`.

PRUNE_THRESH per voice: Tom 0.8, Jill 1.0, Javier 0.3, Paulina 0.4, Felix 0.996.

spfy: the half-phone prune block in `spfy/src/cli/spfy_synth.c` (search for `FUN_08e88830`);
`SPFY_NO_HP_EARLY_EXIT`, `SPFY_NO_HP_PRUNE_BIN39_GUARD` and `SPFY_NO_HP_PRUNE` switch the parts
off for comparison.

## Viterbi

Every vendor voice runs `USelGraph::ViterbiWithJoinCache` (`0x08E8B620`), the `hash` path
(`use_joincache 1`). `USelGraph::Viterbi` (`0x08E8EDD0`) computes joins from edge frames instead
(`use_edgeframes`); no voice ships edge frames.

The forward pass adds, for each candidate, its target cost plus the cheapest predecessor's
accumulated cost plus the join cost from that predecessor. Each slot is re-sorted with the
engine's unstable sort (`FUN_08e8b580`) before the pass, so the order of tied cells is part of
the behaviour. spfy: `spfy/src/usel/viterbi.c` (the DAG search and `engine_fwd_sort`) with the
join cost in `dag_join_cb` (`spfy/src/cli/spfy_synth.c`).

### Natural continuation

If the current candidate is the unit right after the predecessor's last unit
(`curr == prev + 1`) and its `continues` byte is set, the join costs 0 without a lookup. On
Paulina (no `continues` byte; the loader stores 1) every `uid + 1` pair is free.

### Join-cache lookup

Otherwise the engine probes `hash`: `cell[rows[curr] + prev]`, a hit when the cell key equals
`curr` (FORMATS.md, `hash`). A hit's cost is accumulated as stored, with no weight or offset:
`JOIN_COST_WEIGHT` and `JOIN_COST_OFFSET` were applied when the table was built. Applying them
again at run time drops Tom's parity from 100% to 93.2%.

### Cache misses: MISSING_JOIN_COST and the F0-edge curve

A miss costs `MISSING_JOIN_COST` (1000.0; no vendor VCF sets it), plus, when a gate passes,

```
F0_EDGE_CHANGE_WEIGHT * hist[clamp(f0_end(curr) - offset - last_voiced_f0_mid, 0, n - 1)]
```

with `hist` and `offset` (-50) from the VIN `hist` chunk. The engine carries two per-candidate
counters along the chosen path: `c7c`, the `f0_mid` byte of the last voiced unit (a unit is
voiced when `f0_mid >= 21`), and `c80`, a distance since that voiced unit. The curve is charged
only when `f0_end(curr) > 20`, `prev.c7c > 20` and `prev.c80 < 15`.

How `c80` is kept depends on `GET_RID_OF_PATH_F0` (config `+0x94`). When it is 0 (Javier,
Paulina) `c80` is a running counter and the curve can fire. When it is 1 (Tom, Jill, Felix) an
unvoiced unit resets `c80` to 100, so the gate only passes right after a voiced unit. The value
has to be read per voice.

spfy: `dag_join_cb` and `load_f0_hist_curve` in `spfy/src/cli/spfy_synth.c`; the counters in
`spfy/src/usel/viterbi.c`.

### Backtrack

`0x8E8DE20` walks the predecessor links back from the cheapest final cell. Multi-unit candidates
expand to their runs. The result is the unit list WSOLA receives.

## Join cost formula

How the vendor computed the cached `hash` values, recovered from the edge-frames scorer that
still ships in `SWIttsUSel.dll`:

- Each unit has a start-edge and an end-edge frame of `dim` floats. Dimension 0 is F0,
  dimension 1 is disabled (its weight is computed and then set to 0), dimensions 2+ are spectral.
- Kernel (`FUN_08e8c440`): `|X0 - Y0| * w0` when both F0 values exceed a threshold, plus
  `sum (Xk - Yk)^2 * wk` over k >= 1.
- Weights (`load_edge_frames`): inverse standard deviation over all frames; dims 2+ are also
  divided by `2 * dim - 4`.
- Boundary distance (`FUN_08e8d3a0`), a sum:

  ```
  raw = kernel(end(L), end(R - 1)) + 2 * kernel(end(L), start(R)) + kernel(start(L + 1), start(R))
  ```

- Cached value: 0 for `R == L + 1`, else `raw * JOIN_COST_WEIGHT + JOIN_COST_OFFSET`. Jill's
  smallest non-zero cell (0.2826 against an offset of 0.15) fits.
- The edge-frames path maps `raw` by the voicing of the two phones instead (`V0_JCW`/`V0_JCO`
  for neither voiced, `V1_*` for one, `V2_*` for both); no shipped VCF sets them.

The spectral content of dims 2+ is not recoverable from the reader, so a rebuilt `hash` cannot be
byte-identical to the vendor's; spfy's builder (`spfy/src/vb/join_cost.c`,
`spfy/src/usel/hash_build.c`) matches the structure and the distribution instead.

## Config struct

USel's per-voice config, filled by `FUN_08e90dc0` from the VCF:

| Offset | Param | Offset | Param |
|---|---|---|---|
| `+0x00` | `SKIP_WORDS` | `+0x48` | `HALFPHONE_CAND_MAX_UNITS` (default 50) |
| `+0x04` | `SKIP_SYLS` | `+0x4C` | `HALFPHONE_CAND_PRUNE_THRESH` |
| `+0x08` | `STATS_LOG_FILE` | `+0x50` | `HALFPHONE_CAND_PRUNE_SLOPE` |
| `+0x0C` | `LOG_COMPONENT_SCORES` | `+0x54` / `+0x58` | `SYL_CAND_PRUNE_THRESH` / `_SLOPE` |
| `+0x10` | `PHRASE_POS_MISMATCH_COST` | `+0x5C` / `+0x60` | `WORD_CAND_PRUNE_THRESH` / `_SLOPE` |
| `+0x14` | `STRESS_MISMATCH_COST` | `+0x64` | `ACTIVE_UNIT_FILE` |
| `+0x18` | `SYL_IN_WORD_MISMATCH_COST` | `+0x68..+0x7C` | `V0_JCW` .. `V2_JCO` |
| `+0x1C` | `WORD_IN_PHRASE_MISMATCH_COST` | `+0x80` | `MISSING_F0_COST` (default 5.0) |
| `+0x20` | `PHONE_IN_SYL_MISMATCH_COST` | `+0x84` | `MISSING_JOIN_COST` (default 1000.0) |
| `+0x24` | `ABS_F0_WEIGHT` | `+0x88` | `ACCENT_PHRASE_SINGLE` |
| `+0x28` | `F0_EDGE_CHANGE_WEIGHT` | `+0x8C` | `APPLY_ALL_F0` |
| `+0x2C` | `JOIN_COST_WEIGHT` | `+0x90` | `APPLY_ALL_F0_EDGE` |
| `+0x30` | `JOIN_COST_OFFSET` | `+0x94` | `GET_RID_OF_PATH_F0` |
| `+0x34` | `DUR_WEIGHT` | `+0x98` | `EMPH_ENABLED` |
| `+0x38` | `UNIT_BIAS_WEIGHT` | `+0x9C..+0xB0` | `EMPH1..3_F0_OFFSET`, `EMPH1..3_DUR_OFFSET` |
| `+0x3C` | `CHUNK_BIAS_WEIGHT` | `+0xB4`, `+0xB5` | `RELOAD_USelExperimentConfig`, `RELOAD_ACTIVE_UNITS` |
| `+0x40` | `DUMP_NETWORK_FILE` | `+0xB8`, `+0xBC` | `DUMP_RANK_STATS_FILE`, `DUMP_SCORE_SCATTER_FILE` |
| `+0x44` | `CONTEXT_COST_WEIGHT` | | |

The `+0x80`/`+0x84`/`+0x94` mapping is confirmed against the Viterbi disassembly and the config
loader's key chain (`spfy/src/usel/viterbi.c`).

## WSOLA

### Unit list and output duration

WSOLA receives the selected units grouped into runs of consecutive uids (one `WsolaUnit` per
run, 1-8 sub-units observed; a sub-unit is exactly one unit-table record). A sub-unit's audio is
read from `indx(name(file_idx)).offset + local_pos * 8`.

A unit's natural length, the duration WSOLA plans with before any rate change, is:

- inside a run: the `local_pos` step to the next unit, `next.local_pos - this.local_pos`;
- for a run's last unit: `dur_like`, read as a signed int16.

The two agree on gap-free successors; they differ at the 40 ms gaps and on the `0xFFFF` units,
which the engine takes as -1 ms. Measured against the engine's WSOLA input: 2,670 of 2,670 units
with this rule, 2,668 with `dur_like` alone (the two misses are Tom uids 14730 and 14731, where
an unsigned read put 65 s of silence into "twentieth"). With no rate tag the output length is
the natural length. spfy: `plan_nat_ms` and `build_unit_plan` in `spfy/src/cli/spfy_synth.c`,
`struct spfy_wsola_unit` in `spfy/src/wsola/wsola.h`.

Rate (`tts.audio.rate`, the `\!rp` tag) scales the target length; stops and affricates are
eligible for `FUN_08ee1640`'s pass-through guard (`spfy_wsola_label_is_plosive`).

### Modes and pitch marks

`SWIttsWsolaConcat` picks the mode from one fact: whether a `pmdata` file is loaded.

- **Mode 1, "Concatenating with WSOLA"**: plain waveform-similarity overlap-add. Every vendor
  voice runs this, because none ships pitch marks; with no pm files the engine has zero marks
  (Frida on stock Tom: mode 1 and 0 marks on every unit).
- **Mode 0, "Concatenating with selective F0 smoothing"**: pitch-synchronous overlap-add at voiced
  joins, using marks from `pmindex`/`pmdata` (FORMATS.md, `pmindex and pmdata`).
  `getPitchMarks` (`FUN_08EE4200`) skips sub-units whose name starts with `pau`.

`apply_target_prosody` gates the duration and amplitude modification path, not the mode.

spfy runs mode 1 (`spfy_wsola_push_engine` in `spfy/src/wsola/wsola.c`). Its optional prosody stage (Speechify 4 mode,
`SPFY_PROSODY_STAGE`) reads the shipped `tom8` pitch marks and skips `pau` the same way; it is
off by default and does not touch the byte-identical path.

### Rate and volume only

The engine's modification surface is duration and amplitude. `FUN_08EE6010` reads the
"Control" relation and `FUN_08EE5EF0` parses exactly two event names, `volume` and `rate`; there
is no pitch event and no pitch scale factor. The `f0tr` predictions do not drive any pitch
modification; they only steer selection. Output pitch is the recordings' pitch, smoothed at joins
in mode 0. Scaling every period in `tom8.pmdata` by 1.25 moved output F0 by 7%, not 20%, with
more jitter: the marks place grains, they do not set pitch.

## Emphasis and ToBI

Vendor behaviour, not implemented in spfy. `SWIttsUSel.dll` contains an emphasis system that no
shipped VCF enables (`EMPH_ENABLED`, `EMPH1..3_F0_OFFSET`, `EMPH1..3_DUR_OFFSET`; config
`+0x98..+0xB0`). With it on, `FUN_08e8a250` reads each word's `word_prominence`; above 2 it gives
the word's stressed syllables emphasis level `prominence - 2`, and the level's offsets shift the
`f0tr` and `durt` targets, biasing selection toward higher, longer units. SSML `<emphasis>`
(content type `application/synthesis+ssml`) sets the prominence; plain text never exceeds 2.
`EMPH_*` names are not in the DTD's list, so enabling it needs the DTD override (FORMATS.md, "The
DTD gate"). The same function builds a ToBI accent code array (H* 1, H+L* 2, L* 3, L+H* 4,
H*+L 5, L*+H 6) that only the emphasis system reads.

## Lexicalizer

`SWIttsLex.dll` loads user dictionaries (XML, Xerces DOM, DTD embedded in the DLL):
`<lexicon xml:lang alphabet type>` with `<entry key>` and one or more
`<definition value alphabet part>`. `alphabet` is `OSR`, `SWItts` or `text`; `type` is `root`,
`main`, `abbreviation` or `mainext`. Among several definitions the best language match wins
(100 exact, 50 on the two-letter prefix, 0 otherwise). Dictionaries are registered under
`tts.engine.dictionaries` in `SWIttsConfig.xml`, each with a priority compared against
`tts.engine.dictionaryDefaultPriorityBase` (10000).

## Provenance

### Festival and Flite lineage

- The offline voice build is Festival clunits: the VIN chunks map onto its stages
  (`ckls`/`cklx` from the utterance and unit naming, `feat` = the `feats` dump with
  `clunits_params` keys, `mean` = EST `meansd`, `hash` = the distance tables, `durt`/`f0tr` = wagon
  trees, `unit` = the catalogue). Festival's cluster trees are not used; `prsl` and the Viterbi
  replace them. `spfy/src/vb` follows the same stage map.
- The phone labels are Festival's `darpa` set minus `axr`, `em`, `nx`, plus `ix` and `xx`. The
  multi-value CART questions are natural classes over the darpa features, hand-tuned (Festival's
  table types `en` as a stop; Speechify groups it with the nasals).
- The ToBI labels in `feat` are Festival's; the `lisp_*` wrappers and the `_z` features are not in
  Festival 1.4.2, 1.4.3 or 2.5.0.
- The runtime (`SWIttsEngine.dll`) embeds Flite, CMU's C Festival: its utterance and relation
  error strings are verbatim Flite and absent from Festival. Build side Festival, run side Flite.

### Build tooling

From the shipped binaries only (PE and Rich headers, PDB paths, CVS keywords):

- All SpeechWorks modules: MSVC 7.1 (compiler 13.10.3077, linker 7.10), built from a CVS branch
  head (`$Name$` empty, revisions `1.1.2.x` / `1.2.2.x`), source tree `Speechify30\ttsEngine`,
  `ttsProxy`, `ttsSAPI`, `ttsDict`.
- The offline voice compiler linked `ttsEngine\src\util`: `SWIttsEngineUtil.dll` exports a
  complete RIFF writer no shipped module calls, and the error catalogue documents its failures
  (FORMATS.md, "Write contract"). The compiler itself never shipped and nothing names it.
- `SWIttsConfig.dll` still carries the paths of the pre-container layout
  (`${tts.voice.name}.CONFIG`, `.PHONES`, ...).
- The front end (`SWIttsFe-*.dll`) comes from a different toolchain (ETI, Delta rules compiled
  into the DLLs; PDB paths under `Speechify30\eti\...\salsa\<lang>`).
