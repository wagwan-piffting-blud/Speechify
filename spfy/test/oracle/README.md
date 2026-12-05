# Oracle: the parity gate against vendor Speechify 3.0.5

The oracle is the original engine: `bin/Speechify.exe` (the server) with the
32-bit client `bin/spfy_dumpwav.exe`. On Linux both run under wine;
`bin/spfy_dumpwav` is the wrapper, and `bin/build_dumpwav.sh` rebuilds the
client with mingw-w64. The claim this directory tests is:

    Speechify output === spfy output, byte for byte, with no SPFY_* variables set.

## The gate: `master_spfy_parity.py`

```sh
python spfy/test/oracle/master_spfy_parity.py --exe <build>/src/cli/spfy_synth
python spfy/test/oracle/master_spfy_parity.py --exe ... --voice felix
python spfy/test/oracle/master_spfy_parity.py --exe ... --all-voices
python spfy/test/oracle/master_spfy_parity.py --exe ... --filter '^text_(001|029)$'
```

`--exe` (or `SPFY_SYNTH_EXE`) is required. It reports four stages, innermost
first; each can pass while the next fails:

| stage | compares | engine side from |
|---|---|---|
| SLOT FIDELITY | per-slot scoring inputs (context, sp targets, CART leaves, pool) | `traces_master*/` |
| PATH UID | the units selected | `traces_master*/` (`viterbi_leave`) |
| EMITTED UNITS | the units handed to synthesis | `traces_master*/` (`wsola_in`) |
| BYTE-IDENTICAL | the samples | `engine_ref/` |

The selection stages run `spfy_synth` with its debug dumps on. The audio stage
renders again with every `SPFY_*` variable stripped (and `SPFY_2_MODE=0`, so a
voice's `.s2m-enable` does not switch on Speechify 2 mode), so it measures the
shipping configuration. It also prints `COVERAGE`: entries in `text` and `spr`
mode are audited, anything else is listed as not audited.

Exit code: 0 parity, 1 a mismatch, 2 a broken or missing answer key. Last
count on Tom: 221/221 byte-identical.

Useful options: `--audio-only` (no selection stages; what a voice without
captured traces gets anyway), `--no-audio`, `--modes slot|uid|both`,
`--allow-missing-traces`, `--json FILE`, `--workers N`, `--single-phrase`,
and `--corpus` / `--traces-master` / `--vin` / `--vdb` / `--vcf` to override
the per-voice defaults. A 16 kHz VDB is refused.

The corpus follows the voice's language and the traces follow its name:

| language | corpus | traces | reference |
|---|---|---|---|
| en-US | `corpus.jsonl` (221: 30 text, 2 spr, 50 single-phoneme, 50 minimal pairs, 49 natural, 39 edge, 1 long text) | `traces_master/` (Tom), `traces_master_<voice>/` | `engine_ref/` (Tom, flat), `engine_ref/<voice>/` |
| es-MX | `corpus_es_MX.jsonl` (100) | `traces_master_<voice>/` | `engine_ref/<voice>/` |
| fr-CA | `corpus_fr_CA.jsonl` (100) | `traces_master_<voice>/` | `engine_ref/<voice>/` |

`audio_compare.py` is the audio stage on its own (the gate imports it), with
per-entry length ratio, NCC and first differing sample: quick iteration on a
`--filter`.

## The speaking-rate gate: `rate_parity.py`

`corpus.jsonl` has no rate tags, so the 221/221 says nothing about `\!rp`.
`rate_parity.py --exe ... [--voice tom]` runs the same comparison over
`corpus_rate.jsonl` (39 entries, built by `generate_rate_corpus.py`) and checks
three structural properties: `\!rp100` / `\!rpr` / `\!rdr` must not match the
untagged baseline, the `\!vp100` control must, and the duration curve against
100/N. Exit 0 means the structural checks pass; byte-identity is reported, not
yet required.

## What is in git and what is not

Tracked:

- the four corpora (`corpus.jsonl`, `corpus_es_MX.jsonl`, `corpus_fr_CA.jsonl`,
  `corpus_rate.jsonl`), and `generate_corpus.py` + `strata/`, which generated
  `corpus.jsonl`.
- `engine_ref/`: the vendor's renders (Git LFS) for the voices in the repo,
  plus `engine_ref/rate/`. Each directory carries an `.engine_key` with the
  hash of every entry's text, the voice, and the engine binary's hash.
  `audio_compare.render_engine()` uses the cached WAVs when the key matches.
  Without the engine installed it uses them as they are and says
  `committed reference (engine not installed, NOT re-verified)`; with the
  engine, a changed engine, voice or text re-renders.

Maintainer-local (ignored), so a fresh clone can run the audio stage and
`--audio-only`, but not the selection stages:

- `traces_master*/`: one unified JSONL per corpus entry, captured with
  `run_frida_capture.py --hook master` (about 1.2 GB).
- `traces/<hook>/<entry>.jsonl`: per-hook Frida captures.
- `engine_ref/` directories of voices no longer in the repo.

## Running the vendor engine

`server_ctl.py` (a copy lives in `bin/`, which is the one the gate imports)
starts, stops and repoints the server. Speechify reads its voice only at
startup, so switching voices rewrites `config/SWIttsConfig.xml` (name and
language) and restarts it:

```sh
python spfy/test/oracle/server_ctl.py status
python spfy/test/oracle/server_ctl.py start
python spfy/test/oracle/server_ctl.py use felix
python spfy/test/oracle/server_ctl.py stop
```

The gate and `audio_compare.py` repoint the server only when a reference has
to be rendered, and put the config back afterwards.

## Frida traces

- `run_frida_capture.py --hook NAME [--filter RE]` attaches to the running
  server, drives every corpus entry through `spfy_dumpwav` and writes
  `traces/<hook>/<entry>.jsonl`. `--hook master` loads the six hooks the gate
  needs in one session and also writes the unified `traces_master/<entry>.jsonl`.
  Hooks live in `viz/frida_hooks/`.
- `capture.py`: make-style wrapper that re-captures only missing or stale
  (entry, hook) pairs.
- `schema_check.py [TRACES_DIR] [--strict]`: validates trace records against
  [TRACE_SCHEMA.md](TRACE_SCHEMA.md).
- `master_compare.py`: the selection-stage machinery the gate reuses.
- `slot_diff.py`: one diverging phrase, slot by slot, engine beside spfy.
- `build_phoneid_table.py`, `fe_sweep_corpus.py`, `pos_sweep_corpus.py`:
  historical one-off helpers from the in-house front-end work (see their
  docstrings).

## Vendor and Speechify 2 mode diagnosis tools

Added 2026-12-01. Each has its usage in its docstring. They render through
`bin/spfy_dumpwav` (vendor) and a local `spfy_synth`.

| tool | does |
|---|---|
| `vendor_bisect.py VOICE "TEXT"` | shortest word prefix where spfy (Speechify 2 mode off) stops matching the vendor, then the first differing sample and the unit there |
| `vendor_arm.py VOICE_DIR VENDOR.wav "TEXT" WORD ARM...` | does one s2x steer or s2m pin row alone reproduce the vendor render |
| `vendor_env_ab.py`, `vendor_texts_ab.py`, `vendor_tie_ab.py` | vendor vs spfy byte parity under several `SPFY_*` arms (text files, a list of texts, or many corpus texts) |
| `vendor_path_cmp.py LOG_SLICE SPFY.ndjson` | vendor traceback (diagnostic tag 6215) vs spfy's picks (`SPFY_UID_DUMP`): first divergence |
| `vendor_diag.py on\|off\|status` | swap in a patched `SWIttsEngine.dll` that allows any diagnostic tag, and back; `off` restores the shipped DLL (sha256-checked) |
| `slot_words.py VOICE_DIR "TEXT"` | per-word phones and units spfy plays, with each slot's emit position |
| `s2m_words.py VOICE_DIR "TEXT"` | the same in Speechify 2 mode, to check against the voice's pins |
| `pick_diff.py`, `run_diff.py` | which picks, or which unit runs, change between two `SPFY_*` arms |
| `tail_align.py A.wav B.wav` | where two WAVs stop matching from the front and from the back |
| `f0_cmp.py LABEL=WAV ...` | F0 contours side by side |
| `apat_list.py FILE.apat` | list an audio-patch (APT1) file |
| `ab_page.py OUT_DIR ...` | a small listening page: reference clips, then arms |
| `fe_pau_target.py P T...` | the FE's pause duration target in float32 |
