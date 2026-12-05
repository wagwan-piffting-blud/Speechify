# Voice file formats

What the files of a Speechify 3.0.5 voice contain, as spfy reads them. Every layout here is
implemented in `spfy/src/voice/`, `spfy/src/usel/`, `spfy/src/cart/` and `spfy/src/common/`, and
mirrored in Python by `viz/parsers/voice.py`. Numbers are measured on the shipped voices unless a
sentence says otherwise. How the engine uses the data is in [ENGINE.md](ENGINE.md); what was tried
and dropped is in [HISTORY.md](HISTORY.md).

## Voice directory

A vendor voice is three files:

| File | Content |
|---|---|
| `<voice>.vin` | the voice index: units, trees, cost tables (RIFF form `svin`) |
| `<voice>8.vdb` | the recordings, 8 kHz G.711 µ-law (RIFF form `WAVE`) |
| `<voice>.vcf` | the voice configuration: weights, cost matrices, file paths (ciphered XML) |

spfy adds files of its own next to them: `<voice>16.vdb` (16 kHz audio in SPZ storage, see
[VDB](#vdb)), `<voice>8.pmindex` / `<voice>8.pmdata` (pitch marks, see
[pmindex and pmdata](#pmindex-and-pmdata)), and the Speechify 2 mode and voice metadata files
(`.s215`, `.s2r`, `voice.json` and others), which [en-US/README.md](../en-US/README.md) describes.

Shipped vendor voices and their unit tables:

| Voice | Unit version | Record size | Units | Recordings | Audio |
|---|---|---|---|---|---|
| en-US Tom | 100006 | 29 | 169,579 | 6,849 | 123.7 min |
| en-US Jill | 100008 | 30 | 185,475 | 6,459 | 148.1 min |
| es-MX Javier | 100006 | 29 | 219,501 | 4,882 | 164.9 min |
| es-MX Paulina | 100005 | 24 | 663,410 | 3,439 | 550.5 min |
| fr-CA Felix | 100006 | 29 | 259,660 | 5,300 | 182.3 min |

TomNOAA (`en-US/tomnoaa`) is Tom's container with 136 more units and one more recording, in
the same format.

## RIFF container

`.vin` and `.vdb` files are RIFF containers written by `SWIttsRiffWriter` in
`SWIttsEngineUtil.dll`. spfy reads them with `spfy/src/common/riff.c` and writes them with
`spfy/src/common/riff_write.c`.

### Encryption

`SWIttsRiffEncryption` has two behaviours: mode 1 XORs every byte with `0xCE`; every other value
leaves the bytes alone (both `readBytes` and `writeBytes` test `mode == 1` and nothing else). The
cipher is stateless: no key schedule, no position term, no reset per chunk. All shipped `.vin`
and `.vdb` files use mode 1.

Everything goes through the same byte routines, so the XOR covers the whole file: the `RIFF`
tag, sizes, the form type, payloads and pad bytes. A pad byte therefore reads `0xCE` on disk.
spfy de-obfuscates the whole `.vin` on load (`spfy/src/common/obfuscation.c`); for a `.vdb` it
leaves the `data` chunk ciphered and XORs each recording as it is read.

### Chunk wire format

Standard RIFF: `RIFF <u32 size> <form>` followed by chunks of `<fourcc> <u32 size> <payload>`,
little-endian, payload padded to an even length. The reader validates that every FOURCC byte is
printable or a space and that each chunk fits in its parent. Several VIN chunks (`unit`, `hash`,
`hist`, `ccos`, `f0tr`, `durt`) contain sub-chunks in the same format.

Primitive encodings used inside payloads:

- strings: `u16` length, then the bytes, no terminator (`writeStringW`; the W means
  word-prefixed, not wide);
- `LIST/INFO` strings: NUL-terminated (`writeStringZ`);
- floats: raw 32-bit little-endian IEEE-754; integers: raw little-endian.

### Write contract

`create` opens the file and writes `RIFF` plus the form type. `openChunk` checks the FOURCC
(each byte `isalnum()` or a space), writes it and a zero size placeholder. `closeChunk` writes one
pad byte if the chunk ended odd, then seeks back and writes `size = end - start - 8`, so the size
excludes the pad. Closing the outermost chunk closes the file. `writeInfoChunk` writes
`LIST/INFO` with `ICOP` = "Copyright <year> SpeechWorks International, Inc. All Rights
Reserved." and `ICRD` = `<year>-<mm>-<dd>`, both from `localtime()` at build time, so every vendor
container carries the date its build tool ran (Tom 2003-05-12, Jill 2003-09-15).

`spfy/src/cli/spfy_riff_roundtrip.c` re-emits a container through `riff_write.c` and compares;
`tom.vin`, `jill.vin`, `tom8.vdb` and `jill8.vdb` come back byte-identical. The RIFF library's
error codes are 3000-3022 in `doc/SpeechifyErrors.en-US.xml`.

## VIN chunks

### Container map

Tom's `tom.vin` (34,264,978 bytes), in file order: `LIST`, `vers`, `cnts`, `feat`, `mean`, `hash`,
`ckls`, `cklx`, `unit`, `f0tr`, `durt`, `ccos`, `prsl`, `hist`. Every vendor voice has the same 14
chunks. `spfy/src/voice/vin_loader.c` records a pointer to each; the per-chunk loaders below
parse them.

Two phone inventories run through the file and must not be confused:

- the **half-phone names** in `feat` key `name` (`aa1, aa2, ae1, ae2, ...`; 92 for the English
  and French voices, 62 for es-MX). A half-phone class is `phone * 2 + side` in this order.
- the **labels** in `ccos/labl` (also `f0tr` and `durt` `trhd/labl`): one entry per phone, in a
  different order. `unit.phone_center` and `unit.phone_ctx` are label indices.

### LIST, vers, cnts

- `LIST/INFO`: `ICOP` and `ICRD`, see [Write contract](#write-contract).
- `vers`: a `u16`-prefixed string. Tom `3.0.0.0alpha`, Jill and Paulina `3.0.0.0`, Javier and
  Felix `3.0.0.0beta`.
- `cnts`: three `u32`: the number of half-phone names (92), the number of `feat` keys (16), the
  number of units (= `unit` record count).

### feat

The feature registry, a dump of Festival clunits `feats` (see ENGINE.md, "Provenance"). Repeated
to the end of the chunk:

```
str  key
u32  n
n x { str value; u32 id }
```

Tom's 16 keys: `name` (92), `start`, `duration`, `dur_z`, `pitch`, `pitch_z`, `voice`,
`voice_z`, `power`, `power_z` (the continuous ones have 0 values), `lisp_initial_boundary_strength`
(3), `lisp_final_boundary_strength` (3), `Syllable.stress` (3), `lisp_mod_tobi_accent` (9),
`lisp_mod_tobi_endtone` (8), `filename` (8,118).

`unit.file_idx` is the stored `id` of a `filename` entry, not its position: the entries are not
in id order (2,345 of Tom's 8,118 differ). Build a dictionary from id to name.

### mean

```
u32  n_classes          // 92 = one row per half-phone name
u32  n_cols             // 8
f32  rows[n_classes][n_cols]
```

The columns are four (mean, standard deviation) pairs, named by the `feat` keys: duration (ms),
pitch (Hz), voicing and power. Tom `aa1`: duration 53.1 / 18.0, pitch 123.8 / 22.1. The pairs are
EST `meansd` output. spfy reads the power columns only, for an opt-in energy term
(`load_mean_power` in `spfy/src/cli/spfy_synth.c`).

### hist

Sub-chunks `head` (`u32 n` = 100, `i32 offset` = -50) and `data` (`f32[n]`). The values are
`-log p` over a byte difference, minimum at bin 49, clipped at about 10.96 at both ends.

It is **not** a z-score histogram for target costs. The engine uses it as the F0-edge curve on a
join-cache miss: the bin is `this unit's f0_end byte - offset - the last voiced f0_mid byte`
(clamped to `0..n-1`), and the value is scaled by `F0_EDGE_CHANGE_WEIGHT`. The gate and the
surrounding logic are in ENGINE.md, "Cache misses: MISSING_JOIN_COST and the F0-edge curve";
spfy loads it in `load_f0_hist_curve` (`spfy/src/cli/spfy_synth.c`).

### unit

Sub-chunks `vers` (`u32` version) and `data` (the records, one per unit, unit id = index).
`spfy/src/voice/unit_table.c` holds the per-version geometry (`UNIT_LAYOUTS[]`).

#### On-disk record

Every record starts with a 12-byte fixed prefix and continues with a variable block whose size
the loader (`load_chunky_index`, `FUN_08e857a0`) computes as

```
11 + (version >= 100007 ? 1 : 0)                   // phone_in_syl
   + (version == 100006 || version == 100008 ? 5 : 0)   // phone_ctx[4] + continues
   + (version >= 100005 ? 1 : 0)                   // context_cost
```

Version 100006 (Tom, TomNOAA, Javier, Felix), 29 bytes:

| Offset | Type | Field | Meaning and use |
|---|---|---|---|
| `+0x00` | u32 | unit_id | equals the record index; spfy checks it |
| `+0x04` | u16 | file_idx | recording, as a `feat/filename` id |
| `+0x06` | u16 | local_pos | start inside the recording, ms |
| `+0x08` | u16 | (zero) | 0 in every shipped voice |
| `+0x0A` | u16 | dur_like | length, ms. The engine reads it as int16: `0xFFFF` is -1 (Tom has 4 such units, Jill 9, Felix 12) |
| `+0x0C` | u8 | sp_syl_in_phrase | column of the `sylInPhraseCosts` matrix |
| `+0x0D` | u8 | sp_syl_type | column of `sylTypeCosts` |
| `+0x0E` | u8 | sp_word_in_phrase | column of `sylInWordCosts` (see the note below) |
| `+0x0F` | u8 | sp_syl_in_word | column of `wordInPhraseCosts` |
| `+0x10` | u8 | f0_start | pitch at the start, see [Unit F0 bytes](#unit-f0-bytes) |
| `+0x11` | u8 | f0_end | pitch at the end |
| `+0x12` | u8 | f0_mid | pitch in the middle; also the voicing flag (voiced when >= 21) |
| `+0x13` | u8 | dur_code | log-duration code read by the D cost (spfy calls it `f0_context`) |
| `+0x14` | u8 | phone_center | the unit's phone, as a label index |
| `+0x15` | u8 | syl_start | 1 on the first unit of a syllable (older notes: `is_first_half`) |
| `+0x16` | u8 | (per voice) | Tom and Jill 3, Javier 4, Felix 5, Paulina 1-8; the loader skips it |
| `+0x17` | u8[4] | phone_ctx | label indices of the two phones before and the two after this one in the original recording (255 = none) |
| `+0x1B` | u8 | continues | 1 when this unit's audio directly continues unit `uid - 1` (older notes: `flag_b`) |
| `+0x1C` | u8 | context_cost | 0 or 100, an additive target-cost term (see ENGINE.md, "Unit bias (context_cost)") |

Notes on the fields that older notes got wrong:

- `+0x0C` is the syllable-in-phrase column and `+0x0D` the syllable-type column, not the reverse
  (distribution sweep: `+0x0C` spans the 10 `sylInPhraseCosts` rows, `+0x0D` the 9
  `sylTypeCosts` rows; CART question type 1 reads `+0x0D`, type 2 reads `+0x0C`).
- The engine prices `+0x0E` with the `sylInWordCosts` matrix and `SYLL_IN_WORD_MISMATCH_COST`,
  and `+0x0F` with `wordInPhraseCosts` and `WORD_IN_PHRASE_MISMATCH_COST`: it stores the two
  matrices at `voice+0x3ac` and `voice+0x470` in that order (read live with Frida). spfy's field
  names follow an earlier reading; the pairing is what selection uses
  (`spfy/src/voice/vcf_matrix.c`).
- `+0x13` is the D-cost byte. The loader copies it to in-memory `+0x12`, and the D cost compares
  it with the `durt` leaf (`anchor_score.c`, `(f0_context - durt_mean) * durt_var`). Nothing
  overwrites it. The ccos label index older notes put here is a separate, computed in-memory
  byte (below). On Tom the byte fits `48.1 * ln(unit ms + 1) - 55.3` (R² 0.92);
  `reveng/s215/tom_restore_build.py` uses `49.35 * ln(phone ms + 1) - 93.48` against the whole
  phone's length.
- `+0x15` is set on about 20% of units (Tom 19.65%, Jill 19.93%), once every ~2.4 phones, and on
  the first unit of every `ckls` `_SYL_` and `_WORD_` span: a syllable start. It does not mark a
  half side. The engine's syllable-advance gate reads it (`anchor_score.c`).
- The half side of a unit is `uid & 1`: units are stored as consecutive (left, right) pairs.
- `+0x1B` is 0 at every one of the +40 ms gaps (below) and at recording starts, 1 on 150,917
  of Tom's 150,918 gap-free successors. It also reads 1 on 467 units that open a recording.

Within a recording 92.7% of successive units are gap-free (`next.local_pos == local_pos +
dur_like`) and 7.25% start exactly 40 ms after the previous unit ends. The 40 ms are present in
the VDB and belong to no unit. No vendor voice has a `local_pos` that goes backwards within a
recording.

#### Record versions

| Version | Size | Differences from 100006 | Shipped |
|---|---|---|---|
| 100004 | 23 | no phone_ctx, continues or context_cost | none |
| 100005 | 24 | no phone_ctx or continues; `+0x16` skipped byte, `+0x17` context_cost | Paulina |
| 100006 | 29 | (above) | Tom, TomNOAA, Javier, Felix |
| 100007 | 25 | `+0x10` phone_in_syl, everything after it one byte later; no phone_ctx or continues | none |
| 100008 | 30 | `+0x10` phone_in_syl, everything after it one byte later | Jill |

`phone_in_syl` is the column of the fifth proscost matrix, `phoneInSylCosts` (1 WordInitial, 2
SyllInitial, 3 SyllMedial, 4 SyllFinal, 5 WordFinal, 6 SyllUnknown). Below 100007 the loader
stores the constant 6. Where `continues` is absent the loader stores 1 for every unit, not 0.
Where phone_ctx is absent spfy fills 255.

From 100007 the fields after `phone_in_syl` keep their meaning and only move one byte; f0_start
is at `+0x11` on Jill. 100004 and 100007 are transcribed from the loader and untested.

#### In-memory record

The vendor loader repacks each record into 24 bytes: the 12-byte prefix loses unit_id and gains
padding, `+0x0E` holds phone_in_syl (or 6), and `+0x0F..+0x12` hold f0_start, f0_end, f0_mid and
dur_code whatever the version. `+0x13` is computed: the unit's half-phone class (below).
`phone_ctx` goes to a separate array at `voice+0xC0`. spfy reads records straight from the
mapped file instead (`spfy_unit_record_get`).

#### Unit F0 bytes

`f0_start`, `f0_end` and `f0_mid` are a log-pitch code, not Hz. 0 (and in practice anything up
to 20) means no pitch. Fitted on Tom's units against pitch measured on the audio:

```
byte ≈ 25.53 * ln(Hz) - 3.49          Hz ≈ exp((byte + 3.49) / 25.53)
```

About 1.5 byte per semitone. Byte 118 is about 118 Hz, which is why the code was long mistaken
for raw Hz: the two agree near Tom's median and diverge away from it (byte 101 is about 60 Hz,
byte 130 about 187 Hz). Evidence: on 1,302 voiced Tom units, reading the bytes as Hz misses the
measured pitch by 23 Hz on average, the fit above by 2.1 bytes; Tom's voiced `f0_mid` bytes have
median 118 and SD 6.3 while the `mean` chunk gives his pitch as 123.8 ± 22.1 Hz; and a builder
that wrote raw Hz into these bytes broke selection (`vb_build1.py`, ASR word error 18.9% to 56.4%).
The fit is approximate for the other voices.

The engine never converts the bytes to Hz. It uses them in the code domain:

- F0 target cost: `(f0_start - f0tr_leaf_mean) * f0tr_leaf_var`, squared and weighted, or
  `MISSING_F0_COST` when `f0_start` is 0. The `f0tr` leaf means are in the same code (Tom
  106.75 to 126.62, about 75 to 164 Hz).
- Join-cache misses: `f0_mid >= 21` marks a voiced unit, and the F0-edge curve is indexed by the
  difference of `f0_end` and the last voiced `f0_mid`, a log-pitch step.

Two spfy paths outside the default synthesis read the bytes as Hz: the legacy PSOLA crossfade
(`spfy_wsola_push_unit_psola`, used only with `SPFY_WSOLA_LEGACY`) and the synthetic marks of
`spfy/tools/gen_pitchmarks.py`. Near Tom's median the error is small.

### Half-phone class

A unit's half-phone class in `feat/name` order is

```
hp_class(uid) = labl_to_feat[ unit[uid].phone_center ] * 2 + (uid & 1)
```

where `labl_to_feat` matches the `ccos/labl` names against the `feat/name` names with the
trailing `1`/`2` removed (only when it is a `1` or `2`: Felix has phones such as `E~` and `ng`).
Verified against a dump of the engine's own table: 169,579 of 169,579 Tom units. The two orders
differ on Tom (`ch dx d dh` against `ch d dh dx`, and `el er en` against `el en er`), are the same
on Jill, Felix and Javier, and differ on 28 of Paulina's 31 labels. `spfy/src/voice/phone_order.c`.

Tom's label table has 47 entries, the last one empty, for 46 phones; Jill and Felix have 46,
the es-MX voices 31.

### ckls and cklx

The word and syllable inventory of the corpus.

`ckls`:

```
u32 n_groups                       // 2: "_WORD_", "_SYL_"
n_groups x {
    str  group
    u32  n
    n x { u32 seq; str text; u32 span_start; u32 span_end; str filename }
}
```

`seq` runs 0..n-1. `span_start..span_end` are unit ids, inclusive, two units per phone, all in
the recording `filename` names. Tom: 5,108 words and 7,918 syllables. Felix's `_WORD_` group is
empty.

`cklx` is the inverted index:

```
u32 n_groups
n_groups x {
    str  group
    u32  n_keys
    n_keys x { str key; u32 n; u32 seq[n] }   // ascending
}
```

Every posting points at a `ckls` record whose text is the key; the postings per group add up to
the group's record count (Tom: 1,075 word keys, 1,350 syllable keys).

### f0tr and durt

The prosody CART trees. Each chunk holds one `trhd` sub-chunk and one or more `tree` sub-chunks.
`f0tr` has a single tree; `durt` has one tree per label (47 for Tom).

`trhd` holds `labl` (`u32 n`, then n strings) and `ques`:

```
u32 n_questions
n_questions x { u8 type; u32 n_values; u32 values[n_values] }
```

A question answers yes when the feature selected by `type` is one of its values. Tom: `f0tr` 22
questions of types 1, 2, 8; `durt` 154 questions of types 1-5 and 8 (Jill's `durt` also uses
9). Which feature each type reads is described in ENGINE.md, "CART predictions"; spfy evaluates
them in `anchor_cart_feat` (`spfy/src/usel/anchor_score.c`).

Most questions test one value. The multi-value sets (23 of Tom's 154 `durt` questions, on the
phone-context types 3 and 4) are natural classes over Festival's darpa phone features with hand
edits, so a question generator has to emit value sets, not single-value tests.

### ques and tree

`tree`:

```
u32 n_nodes
node[0..n_nodes-1]          // variable size, root = node 0
  branch (16 bytes): u32 index; s32 yes (>= 0); u32 no; u32 question
  leaf   (20 bytes): u32 index; s32 -1; u32 0xFFFFFFFF; f32 mean; f32 var
```

`index` is never read. Traversal starts at node 0 and follows `yes`/`no` until a leaf. A leaf's
`mean` is in the domain of the unit byte it is compared with: the log-pitch code for `f0tr`, the
dur_code for `durt`; `var` is used as a multiplier in the cost (`(byte - mean) * var`). Loader:
`spfy/src/cart/cart_load.c`.

### ccos

The phone-context distance tables of the S (context) cost. Not spectral vectors: no voice uses
spectral features at run time.

Sub-chunks `labl` (`u32 N`, then N strings; this is the label order used throughout) and `data`:

```
for hp in 0 .. 2N-1:          // first N: left halves, next N: right halves, by label
    for slot in 0 .. 3:       // context positions: two before, one before, one after, two after
        u32 hp                // validator
        u32 slot              // validator
        f32 tri[N*(N-1)/2]    // row i = 1..N-1, columns 0..i-1
```

Size `2N * 4 * (8 + 2N(N-1))` bytes: 1,628,832 for Tom (N = 47), 1,526,464 for Jill and Felix,
463,264 for es-MX. At load each slot becomes a full symmetric N x N table,
`t[i][j] = t[j][i] = (raw + 0.1) * scale`, diagonal 0, with

| Side | slot 0 | slot 1 | slot 2 | slot 3 |
|---|---|---|---|---|
| left | 0.2 | 1.0 | 0.5 | 0.1 |
| right | 0.1 | 0.5 | 1.0 | 0.2 |

The cost of a candidate is the sum over the four slots of the table entry for (target context
phone, candidate `phone_ctx` phone), see ENGINE.md, "S: phone-context cost (ccos)".
`spfy/src/voice/ccos.c`.

### prsl

The preselection cache: candidate units per half-phone trigram.

```
u32 n_groups
n_groups x {
    u32 n                  // 1 + number of candidates
    u32 key
    u32 cand[n - 1]        // unit ids
}
```

`key = left * 10000 + centre * 100 + right`, in half-phone classes (`feat/name` order). The class
one past the last name (92 for Tom) is a wildcard used by the back-off groups; it appears as
left or right, never as centre. Keys are strictly increasing, so lookups can bisect. Tom: 76,676
groups, 1,089,111 candidates, 1 to 4,831 per group.

Every candidate has the centre's phone. On Paulina it also has the centre's half side; on Tom
and Jill about half the candidates are the other half of that phone. `spfy/src/usel/prsl.h`.

### hash

The join-cost cache. The name is the table organisation, not a digest.

Sub-chunks:

| Sub-chunk | Content |
|---|---|
| `head` | `u32 n_rows`, `u32 n_cells` (Tom 692,190 and 2,416,481) |
| `rows` | `u32 rows[n_rows]`: base offset per right unit |
| `cell` | `u32 key[n_cells]`, then `f32 cost[n_cells]` (two arrays back to back) |

Lookup of the join (left, right) is a single probe of a row-displacement table:

```
i = rows[right] + left
hit if key[i] == right, cost = cost[i]
```

The cell key is the **right** unit id; rows of different right units overlap and the key says
which one a cell belongs to. Empty cells hold key `0xFFFFFFFF` and cost -1.0. `rows[r] == 0` is
not a miss by itself. Confirmed by disassembly at `SWIttsUSel.dll` `0x08E8B7E6` and by a live
capture (`viz/frida_hooks/hash_lookup_hook.js`). `spfy/src/usel/hash.c`.

The stored costs are final: the vendor build applied `JOIN_COST_WEIGHT` and `JOIN_COST_OFFSET`
before writing them, and the engine adds nothing on a hit. Every natural continuation
(`right = left + 1` in the same recording) is stored with cost exactly 0 (Tom: 150,927 such
cells; the cell count with cost 0 is the same). How the costs were computed is in ENGINE.md,
"Join cost formula".

#### No bounds check on the cell array

The vendor loads `key[i]` before it compares anything, with no test against `n_cells`, so a
probe past the end of the array reads out of bounds and the server dies (access violation at
`0x08E8B7E6`, no log line). Since `left` ranges over all unit ids, a container must satisfy

```
n_cells >= max(rows[]) + n_rows
```

Every vendor voice meets it with equality (Tom 1,724,291 + 692,190 = 2,416,481). spfy's lookup
has a bounds guard and treats an out-of-range probe as a miss, so spfy cannot detect a narrow
table; the rule is enforced when building (`spfy/src/usel/hash_build.c` pads the table) and
checked by `spfy_vb_verify`.

## VDB

Chunks `LIST`, `fmt `, `indx`, `data`.

`fmt ` is a 16-byte WAVE header. The format tag alone decides the storage: tag 7 is µ-law, one
byte per sample, even though Tom's header advertises 16 bits and a block align of 2; tag 1 is
PCM16; tag `0x535A` is spfy's SPZ storage. `spfy/src/voice/vdb_loader.c`.

`indx`:

```
u32 count                               // entries including a final sentinel
count x { u32 offset; str name }        // byte offset into data; sentinel: offset = data size, name ""
```

A recording is the bytes from its entry's offset to the next entry's offset. Tom has 8,138 named
entries, 1,289 of them empty, so 6,849 recordings with audio. The indx order is not the
`feat/filename` order: the engine resolves `unit.file_idx` to a name through `feat`, then looks
the name up in `indx`.

`data` is the recordings back to back with no internal structure. Vendor `data` is 8 kHz
G.711 µ-law (`spfy/src/wsola/ulaw.c`), so one ms is 8 bytes. Tom: 59,374,776 bytes = 123.7 min,
recordings 49 to 6,063 ms, mean 1,084 ms. A unit's audio starts at `offset + local_pos * 8` and
runs `dur_like * 8` bytes.

SPZ (`<voice>16.vdb`, written by spfy's builders, never by the vendor) keeps `indx` offsets as
PCM16 byte offsets so all position arithmetic is unchanged; the `data` chunk is
`"SPZ1" u32 n, u32 pcm_bytes` or `"SPZ2" u32 n, u32 pcm_bytes, u32 qstep`, then `n x (u32 off,
u32 len)`, then one coded blob per entry, decoded on first read. The encoder is
`en-US/crysmara/build_tools/spz.py`.

## VCF

### Cipher

Each plaintext byte is written as two uppercase hexadecimal digits, and each digit's ASCII code
is XORed with `0xED`: `'0'..'9'` become `0xDD 0xDC 0xDF 0xDE 0xD9 0xD8 0xDB 0xDA 0xD5 0xD4`,
`'A'..'F'` become `0xAC 0xAF 0xAE 0xA9 0xA8 0xAB`. The file is twice the plaintext size (Tom
46,650 bytes). `spfy/src/voice/vcf_loader.c`; `en-US/crsmara/build_tools/vcf_variant.py`
(`decrypt`) does the same in Python.

### Plaintext and parameters

ISO-8859-1 XML, `<!DOCTYPE SWIttsConfig PUBLIC "-//SpeechWorks//DTD SPEECHIFY CONFIG 1.0//EN"
"SWIttsConfig.dtd">`, one `<lang>` element holding `<param name="tts.voiceCfg.X">` elements
with a `<value>` or several `<namedValue name="...">` children. Tom has 72 params.

The ones the selection reads, with the vendor values:

| Param | Tom | Jill | Javier | Paulina | Felix |
|---|---|---|---|---|---|
| `JOIN_COST_WEIGHT` | 0.7 | 1.75 | 0.5 | 0.2 | 2.5 |
| `JOIN_COST_OFFSET` | 0.2 | 0.15 | 0.2 | 0.2 | 0.5 |
| `CONTEXT_COST_WEIGHT` | 1 | 1.75 | 1.8 | 1 | 1.0 |
| `DUR_WEIGHT` | 0.3 | 0.2 | 0.015 | 0.03 | 0.10 |
| `ABS_F0_WEIGHT` | 0.2 | 0.3 | 0.05 | 0.2 | 0.3 |
| `F0_EDGE_CHANGE_WEIGHT` | 0.6 | 1.5 | 0.1 | 0.5 | 0.9 |
| `UNIT_BIAS_WEIGHT` | 0.25 | 0.1 | 0.25 | 0.25 | 0.1 |
| `CHUNK_BIAS_WEIGHT` | 0.25 | 0.1 | 0.25 | 0.25 | 0.1 |
| `HALFPHONE_CAND_PRUNE_THRESH` | 0.8 | 1.0 | 0.3 | 0.4 | 0.996 |
| `HALFPHONE_CAND_PRUNE_SLOPE` | 0.005 | 0.005 | 0.005 | 0.005 | 0.005 |
| `GET_RID_OF_PATH_F0` | 1 | 1 | absent | absent | 1 |
| `PHONE_IN_SYL_MISMATCH_COST` | 0 | 0.3 | | | |
| `use_joincache` / `use_edgeframes` | 1 / 0 | 1 / 0 | 1 / 0 | 1 / 0 | 1 / 0 |

`JOIN_COST_WEIGHT` and `JOIN_COST_OFFSET` were applied when the `hash` was built and are not
used at run time. No vendor VCF sets `MISSING_JOIN_COST` or `MISSING_F0_COST`; the engine
defaults are 1000.0 and 5.0. `CHUNK_BIAS_WEIGHT`'s use is unknown. The file paths are templates:
`index` = `${xml:base}/${tts.voice.name}.vin`, `speechdb` =
`${xml:base}/${tts.voice.name}${tts.voice.format}.vdb`. `phones` lists every phone with a voicing
annotation (`voiced vowel`, `voiced` or empty).

### proscost matrices

`tts.voiceCfg.proscost.<matrix>.<row>` params, one per row, each holding one `namedValue` per
column; the row is the target's value, the column the candidate's unit byte. Tom ships four:

| Matrix | Size | Values | Unit byte |
|---|---|---|---|
| `sylInPhraseCosts` | 10 x 10 | UNDEF, PhrInitial, PhrMedial, PhrFinal, PhrSingle, SentFinal, WordInit, WordMedial, WordFinal, ContextUnknown | `+0x0C` |
| `sylTypeCosts` | 9 x 9 | UNDEF, Unstressed, Stressed, PA, FirstPA, FirstPAInPhrase, LastPAInPhrase, LastPAInSent, SylUnknown | `+0x0D` |
| `sylInWordCosts` | 7 x 7 | UNDEF, NoAccent, BeforeAccent, OnAccent, PostAccent, PostPostAccent, AccUnknown | `+0x0E` |
| `wordInPhraseCosts` | 7 x 7 | UNDEF, WordPhrInitial, WordPhrMedial, WordPhrFinal, WordPhrUnknown, WordSentInitial, WordSentFinal | `+0x0F` |

Jill also ships `phoneInSylCosts` (7 x 7, see [Record versions](#record-versions)). 100 marks a
forbidden pair. spfy loads them in `spfy/src/voice/vcf_matrix.c`.

### The DTD gate

`SWIttsConfig.dll` validates a VCF against a DTD embedded in the DLL, resolved from the `PUBLIC`
id; the `config/SWIttsConfig.dtd` on disk is not the one used and has no `voiceCfg` names. The
embedded DTD enumerates 122 `tts.voiceCfg.*` names. A param outside the list makes the server
exit at startup (rc 5, "Attribute 'name' does not match its defined enumeration or notation
list"). `pmindex`, `pmdata`, `apply_target_prosody`, `use_prosody`, `dur_mods` and `amp_mods` are
not in the list.

An internal DTD subset is read before the external one, and the first declaration of an
attribute wins, so this lifts the restriction without patching the DLL:

```xml
<!DOCTYPE SWIttsConfig PUBLIC "-//SpeechWorks//DTD SPEECHIFY CONFIG 1.0//EN"
                       "SWIttsConfig.dtd" [
<!ATTLIST param name NMTOKEN #REQUIRED >
]>
```

spfy's own VCF reader has no DTD and accepts any name. `vcf_variant.py` refuses to add an
unlisted name unless told to.

## pmindex and pmdata

Pitch marks for the vendor WSOLA's mode 0 and for spfy's optional prosody stage. The vendor
reads them only when both `tts.voiceCfg.pmindex` and `tts.voiceCfg.pmdata` are set (which needs
the DTD override above); no vendor voice ships them. spfy ships `tom8` and `tomnoaa8` pairs
next to the VDB and finds them by name (`spfy_pmarks_stem_for_vdb` in
`spfy/src/prosody/pmarks.c`).

Both files are **big-endian**.

`pmindex`, `u32` words:

| Word | Meaning |
|---|---|
| `[0]` | sample rate the marks were measured at (8000 or 16000) |
| `[1]`, `[2]` | reserved, 0 |
| `[3 + 2k]` | offset of unit k's marks in pmdata, in int16 elements |
| `[4 + 2k]` | number of marks of unit k |

Size `12 + 8 * n_units`, keyed by unit id (Tom: 1,356,644 bytes for 169,579 units).

`pmdata`: a flat array of signed int16 pitch periods in samples. The engine sign-extends them and
cumulative-sums them into positions; a unit's periods add up to about `dur_like * 8` at 8 kHz.
When the VDB rate differs from `pmindex[0]` the values are doubled or halved. The vendor's
`getPitchMarks` (`FUN_08EE4200`) skips units whose phone name starts with `pau`.

`spfy/tools/gen_pitchmarks_real.py` measures the marks from the audio (it wrote the shipped
pairs); `spfy/tools/gen_pitchmarks.py` synthesises them from the unit F0 bytes.

## Builder invariants

Rules a voice builder has to keep that no loader checks:

- **local_pos does not go backwards within a recording.** Units of one recording with a
  `local_pos` lower than their predecessor's crashed `SWIttsWsola.dll` on long texts (access
  violation at `0x8EE41C7`, a `rep movsd` in the VDB page copy, no log line) in the 2026-03
  builds. No vendor voice has one.
- **`file_idx` is a `feat/filename` id**, and the audio is found by name, never by position in
  `indx`.
- **Units stay inside their recording**: `(local_pos + dur_like) * 8` must not exceed the
  recording's byte size at 8 kHz, or WSOLA reports "File end is beyond the speech DB end". An
  empty recording needs `local_pos = dur_like = 0`.
- **The hash cell array covers every probe**: `n_cells >= max(rows[]) + n_rows`, see
  [No bounds check on the cell array](#no-bounds-check-on-the-cell-array).
- **New VCF params need the DTD override**, see [The DTD gate](#the-dtd-gate).
- **The unit F0 bytes are the log-pitch code**, see [Unit F0 bytes](#unit-f0-bytes).

`spfy_vb_verify` (`spfy/src/cli/spfy_vb_verify.c`) checks the hash rule and others on a built voice.
