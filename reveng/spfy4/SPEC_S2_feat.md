# S2 — `feat`: the feature registry

`feat` is the voice's **schema**, not its data. It declares the feature keys and
enumerates the legal values of the categorical ones. The per-unit values live in
`unit`.

That makes the Festival mapping tighter than "dump_features":

| Festival / EST | Speechify |
|---|---|
| `wagon_field_desc` → the `.desc` file | **`feat`** |
| `acost:dump_features` → `feats/<utype>.feats` | per-unit records in `unit` |
| `acost:save_catalogue` → `EST_File index` | catalogue part of `unit` |

A wagon `.desc` line is `( name float )` or `( name a b c )` — a key plus either
a continuous marker or an enumerated value set. `feat` is the binary form of
exactly that.

## Wire format

```
repeated until end of chunk:
    u16   key_len
    char  key_name[key_len]
    u32   entry_count            /* 0 => continuous */
    repeated entry_count times:
        u16   name_len
        char  name[name_len]
        u32   index              /* sequential 0..entry_count-1 */
```

## The 16 keys, measured from `en-US/jill/jill.vin`

```
cnts: name_variants=92  feature_keys=16  units=185,475
```

| # | Key | Kind | `entry_count` (jill) | Values |
|---|-----|------|----------------------|--------|
| 1 | `name` | categorical | 92 | `aa1,aa2 … zh2` — 46 phones × 2 halves |
| 2 | `start` | continuous | 0 | utterance-relative start |
| 3 | `duration` | continuous | 0 | |
| 4 | `dur_z` | continuous | 0 | |
| 5 | `pitch` | continuous | 0 | |
| 6 | `pitch_z` | continuous | 0 | |
| 7 | `voice` | continuous | 0 | |
| 8 | `voice_z` | continuous | 0 | |
| 9 | `power` | continuous | 0 | |
| 10 | `power_z` | continuous | 0 | |
| 11 | `lisp_initial_boundary_strength` | categorical | 3 | `0,1,2` |
| 12 | `lisp_final_boundary_strength` | categorical | 3 | `0,1,2` |
| 13 | `Syllable.stress` | categorical | 3 | `0,1,2` |
| 14 | `lisp_mod_tobi_accent` | categorical | 9 | `!H*,0,H*,L*,L*+H,L+!H*,L+H*,NONE,OTHER` |
| 15 | `lisp_mod_tobi_endtone` | categorical | 8 | `0,H-,H-H%,L-,L-H%,L-L%,NONE,OTHER` |
| 16 | `filename` | categorical | **7,870** | `date_001 … weather7_082` |

Notes that matter for a generator:

- The **8 continuous features excluding `start`** — `duration dur_z pitch
  pitch_z voice voice_z power power_z` — are exactly the 8 columns of the
  `mean` chunk (92 classes × 8). S3 and S2 must agree on that ordering or the
  Z-scores are silently wrong.
- `lisp_mod_tobi_*` values are Festival's f2b ToBI inventory verbatim
  (`lib/tobi_rules.scm`); only the `lisp_` wrapper names are non-stock. The
  three sentinels `0`, `NONE`, `OTHER` are ours to emit.
- `filename` is the utterance inventory. Jill's 7,870 recorded prompts are
  organised in **domain blocks** (`date_*`, `weather*_*`, …). Its
  `entry_count` is the honest measure of corpus variety for a voice.

## Invariants a generator must hold

```
cnts[0] == feat["name"].entry_count          (92 for a 46-phone en-US set)
cnts[1] == number of keys in feat            (16)
cnts[2] == record count in unit
feat["name"].entry_count == 2 × phone count in durt/f0tr trhd/labl
```

## Generation rules

1. **Linguistic values come from `spfy/src/fe`.** `Syllable.stress`, the two
   boundary strengths and both ToBI keys are FE outputs. Reading them from
   anywhere else reintroduces the train/serve skew the in-tree FE exists to
   eliminate.
2. **Acoustic values come from the render + F0 track**, and the `_z` columns
   are derived in S3, not measured independently.
3. **Key order is part of the format.** The `unit` records are positional
   against this registry; do not sort the keys.
4. `filename` indices are the join back to source audio and must stay stable
   across a rebuild, or `unit` records point at the wrong recording.
