# Anchor pre_dp scorer: Python reference

Python reference for `spfy/src/usel/anchor_score.c`, the engine's anchor
candidate pre_dp cost (`FUN_08e8ce60` with `FUN_08e8adc0`, `FUN_08e897b0`,
`FUN_08e89530`, `FUN_08e893b0`). The C port is what `spfy_synth` runs; this is
kept to check it against and to read the algorithm in one place.

## Files

- `anchor_predp_v7.py`: the reference. Compares its top candidate with the
  engine's on every anchor slot in the Frida traces.
- `anchor_predp_v6.py`: the previous round, kept for diffing.
- `vcf_parse.py`: VCF nibble cipher decoder and proscost matrix loader.
- `ccos_parse.py`: `ccos` chunk parser to a flat float table.
- `cklx_ckls_parse.py`: `cklx` / `ckls` chunk-table parser.
- `build_hpclass_table.py`: rebuilds Tom's per-unit hp_class table from a
  Frida `unit_hpclass_dump` capture.

## Run

```sh
python spfy/test/anchor_score/anchor_predp_v7.py
```

It reads `en-US/tom/tom.vin` / `tom.vcf`, `spfy/data/tom_hpclass.bin`, and the
`anchor_score` and related Frida traces under `spfy/test/oracle/traces/`.
Those traces are maintainer-local (not in git), so the script does not run from
a fresh clone. Last run (2026-12-05):

```
slots: 179
top-N pre_dp == actual: 179/179  (100.00%)
```

## Algorithm

1. Per posting: 4-cell `ccos` at the boundary (first/last hp context against
   the span's start/end phone context).
2. Dynamic-threshold pruning: drop candidates with cost >= norm + best so far.
3. 50-bin histogram pruning (bin width 0.1 at `DAT_971d8`, norm 50 at
   `DAT_98a24`).
4. For the survivors: `ccos_4cell + FLAG_sum * w_3c * 0.01 + SP span +
   D span (pooled Mahalanobis) + F0 span (per-unit Mahalanobis, gated on
   voicing at unit_mem+0x13)`.

## hp_class

The engine derives each unit's hp_class from the VIN at load time.
`spfy/data/tom_hpclass.bin` (Tom's per-unit `unit_mem+0x13`, captured from the
engine) is kept as the reference that derivation is checked against
(`spfy_dump_voice --hpclass`) and as this script's input. To re-capture it:

```sh
python spfy/test/oracle/run_frida_capture.py --hook unit_hpclass_dump --filter text_002
python spfy/test/anchor_score/build_hpclass_table.py
```

The second step writes `<system temp dir>/unit_hpclass_table.bin`; copy it to
`spfy/data/tom_hpclass.bin`.
