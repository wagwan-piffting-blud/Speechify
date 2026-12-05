# Decompilation datasets: SWIttsFe-en-US.dll and SWIttsUSel.dll

Frozen evidence from the static analysis of two vendor DLLs, made in May 2026
before most of the engine was ported. Kept because spfy source comments and
`reveng/` notes cite it; it is not regenerated and not maintained. Function
names are Ghidra's auto names (`FUN_xxxxxxxx`) from that pass, not the names
the project has assigned since; `spfy/src` comments and
`spfy/src/host_emu/PROTOCOL.md` carry those. The DLLs themselves
(`bin/SWIttsFe-en-US.dll`, `bin/SWIttsUSel.dll`) have not changed, so the
addresses still hold.

| directory | DLL | functions | strings | tier-3 briefs |
|---|---|---:|---:|---:|
| `spfy/fe-decomp/` | `SWIttsFe-en-US.dll` (image base `07dd0000`) | 2,176 | 438 | 49 |
| `spfy/usel-decomp/` | `SWIttsUSel.dll` (image base `08e80000`) | 375 | 611 | 17 |

Each directory holds:

- `analysis.db`: SQLite, the whole dataset (schema below). Open it read-only.
- `reports/summary.md`: tier and tag counts, seed functions.
- `reports/tier3/<address>_<name>.md`: one brief per tier-3 function:
  signature, size, tags, callers, callees, string references and the
  decompiled C.

## How it was made

1. A Ghidra script (`export_analysis_v2.java`, not in this repo) exported every
   function's decompilation, call edges and string references to JSONL.
2. `spfy/tts_triage.py` ran the pipeline over that export:
   `ingest`, `tag`, `seed`, `neighbors`, `tier`, `report`, `brief`. Seeds come
   from `DEFAULT_SEED_TERMS` in that file; tier 3 is "deep dive".

The JSONL exports and the tier-2 LLM batches were never committed. The reports
can be rebuilt from the committed database
(`python spfy/tts_triage.py brief spfy/fe-decomp/analysis.db --out <dir>`),
but nothing needs that: treat the committed reports as the record.

`tts_triage.py` also queries a database directly:
`stats <db>`, `grep <db> <term>`, `show <db> <address>`.

## Schema

```sql
functions(address PK, name, size, instructions, basic_blocks, params,
          calling_convention, signature, frame_size, decompile_ok, decompiled)
callers(callee_addr, caller_addr)
callees(caller_addr, callee_name, callee_addr)
string_refs(func_addr, instr_addr, target_addr, encoding, value)
strings(address PK, length, type, xrefs, value)
tags(func_addr, tag);  tiers(func_addr, tier, reason);  seeds(...)
program(...);  neighborhood(...)
```

Addresses are lowercase hex without `0x`. Counts in `fe-decomp/analysis.db`:
110,671 caller edges, 22,657 callee edges, 3,652 string references.

## What the FE briefs cover

| addresses | what |
|---|---|
| `0836b9f0`-`0836bba0` | inner functions of the FE object's DictionarySet vtable slots 27-38 (see `spfy/src/host_emu/PROTOCOL.md`) |
| `0836fbf0`-`08371a40` | `UserDict::` and `DictionarySet::` methods, named from their `"Entering ClassName::method\n"` debug strings |
| `0836dba0` | voice constructor: builds an `audio_state` at `voice+0x64` holding the literal `"audio.cdv"` and a 317-byte Klatt parameter struct |
| `0837f380`-`08380160` | an internal "Delta" subsystem (strings `DELTIO`, `"\ndelta insert [..."`, `delta project`) |
| `0838a0d0`-`0838a410` | an embedded IBM KlattID v4.0 (1996/97) formant synthesiser; main loop `FUN_0838a410` (7,291 bytes), default parameters at `DAT_084ad798` |

The seed terms had no prosody vocabulary, so the A/B declination
(`ADeclnScale` / `BDeclnScale`) and ToBI tone (`bound_tone`, `phr_tone`,
`nuc_tone`) code is not among the briefs; query `string_refs` in
`analysis.db` for it.

## USel briefs that spfy code refers to

| brief | what |
|---|---|
| `08e857a0` | `load_chunky_index`, the VIN chunk-index loader (cited by `spfy/src/voice/unit_table.c`) |
| `08e8adc0` | the `ccos` context-cost reduction with its histogram prune |
| `08e8b620` | `USelGraph::ViterbiWithJoinCache`, the Viterbi over the `hash` join table |
| `08e8ce60` | the anchor cost driver |
| `08e8de20` | per-node mean target |
| `08e8edd0` | the edge-frames join cost (no table lookup) |
| `08e8fb20` | the duration extractor |
| `08e90dc0` | FE-init defaults, including `MISSING_JOIN_COST` = 1000.0 |
