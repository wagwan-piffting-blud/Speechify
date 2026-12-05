# Vendor trace JSONL schema

Records written by the Frida hooks in `viz/frida_hooks/` while they run
inside the vendor `Speechify.exe`, as `run_frida_capture.py` stores them. This
schema is for vendor traces only. spfy's own trace (`spfy_synth_trace
--trace-stream`) is a different stream with different records (`meta`,
`phrase`, `word`, `slot`, `cand`, `viterbi`, `pick`, `unit`, `done`, and the
`s2m_*` events); it is described in `SPFY_README.md`, "The trace stream".

`schema_check.py` checks these records; its `SCHEMAS` dict is the transcription
of this file and holds the required fields of each type. Checked against the
hook sources and the local traces (2,534 files, 0 malformed) on 2026-12-05.

## Files

- `traces/<hook>/<entry_id>.jsonl`: one file per hook and corpus entry.
- `traces_master*/<entry_id>.jsonl`: the unified capture
  (`run_frida_capture.py --hook master`) that `master_spfy_parity.py` reads:
  the records of six hooks (`wsola_buffer`, `prsl_slot`, `cart_walks_safe`,
  `inner_scorer`, `viterbi_dp`, `anchor_components`) in one file, each with
  `hook_origin` (the hook's name), `master_seq` (a counter across all hooks in
  send order) and, for records that arrived in a batch, `sub_idx` (position in
  the batch).

Both are maintainer-local (ignored by git). Hooks send `<type>_batch` messages;
the capture script unrolls them, so files hold only the per-record form.
Pointer-valued fields (`this_ptr`, `*_ptr`, `forest`, ...) are addresses in the
traced process, useful only for correlating records of one run.

## wsola_in

One per utterance handed to WSOLA (`wsola_buffer_hook.js`): the units actually
emitted. The gate's EMITTED UNITS stage reads it.

```json
{"type": "wsola_in", "utt": 1, "n_units": 46,
 "units": [{"uid": 0, "lp": 1, "dl": 0}, {"uid": 63179, "lp": 6, "dl": 0}, ...]}
```

## prsl_slot

One per half-phone slot, at the leave of `FUN_08e91dc0` (`USelNetwork::AddUnit`)
(`prsl_slot_hook.js`): the preselection context and candidate pool.

```json
{"type": "prsl_slot", "n": 1, "slot": 0, "this_ptr": 18148512,
 "caller_addr": "0x8e92177", "n_cands": 1, "ctx": [64, 64, 64, 70, 44], "uids": [0]}
```

`ctx` is the five phone IDs at slot-4, slot-2, slot, slot+2, slot+4. A record
whose struct could not be read carries only `n`, `slot`, `this_ptr`,
`caller_addr`, and fails the check.

## inner_scorer

One per slot at `FUN_08e88de0` (`USelNetworkSlice::all_half_phone_costs`)
(`inner_scorer_hook.js`).

| field | meaning |
|---|---|
| `n`, `slot`, `this_ptr`, `net_ptr` | call count, slot, slice and network pointers |
| `sp_target` | the five SP target indices (rows into the five proscost matrices) |
| `emph` | `{idx, flag, weight_8c, dat_857c}` emphasis inputs |
| `weights` | `{sp[5], f0, d, flag, ccos, w_4c, miss_f0}` from the slice's weight struct |
| `cand_totals` | `[[uid, total], ...]` after scoring |
| `cand_components` | `[[d, f0, sp, ccos], ...]` per candidate |
| `cand0_bytes`, `cand0_bytes_enter` | raw first candidate entry, slots 0-1 only |

The hook writes 1 to the weight struct's byte at +0xc once per session so the
engine stores the per-component costs (`cand_components`); this is a debug
store on per-utterance scratch and does not change the totals. The same hook
also sends one-off side records (`flag_const`, `join_consts`, `hp_class_remap`,
`ccos_cell_probe`, ...), which the checker reports as unknown types.

## cart_walk

One per CART walk (`cart_walks_safe_hook.js`, written to `traces/cart_walks/`).

```json
{"type": "cart_walk", "n": 1, "tree": "durt", "slot": 0, "phone_idx": 32,
 "questions": [], "leaf_mean": 192.51, "leaf_var": 0.09697}
```

`questions` is empty: the hook that recorded the visited questions
(`cart_walks_hook.js`) hooked inside the scoring loop, crashed the server, and
was retired 2026-05-05. Only the 32 seed entries' old captures have them.

## cart_walker_args

One per CART walker entry (`cart_walker_args_hook.js`): the feature values the
walker can test.

```json
{"type": "cart_walker_args", "n": 1, "tree": "durt", "slot": 0, "phone_idx": 32,
 "forest": 47093320, "ecx": 1, "ebx": 32,
 "q1": 1, "q2": 2, "q3": 32, "q4": 5, "q5": 1, "q7": 0, "q8": 4, "q9": 5}
```

`phone_idx` is null for `f0tr` (one tree); `q3`, `q4`, `q5`, `q9` are 0 for
`f0tr` and `q7` is 0 for `durt`.

## inner_scorer_durt

One per call to the duration CART walker `FUN_08e87d90` made from the inner
scorer (`inner_scorer_durt_hook.js`).

```json
{"type": "inner_scorer_durt", "n": 132, "utt": 0, "slot": 65,
 "node_addr": "0x4c44308", "mean": 136.918, "inv_std": 0.0693761}
```

## viterbi_enter / viterbi_leave

One pair per utterance at `FUN_08e8b620` (`USelGraph::ViterbiWithJoinCache`)
(`viterbi_dp_hook.js`): the whole candidate graph before and after the DP.

| field | meaning |
|---|---|
| `stage` | `enter` or `leave` |
| `n_call`, `this_ptr`, `n_slots` | |
| `slots` | per slot: `slot`, `slice_ptr`, `n_cands`, `n_preds`, `preds`, and `cands`: `i`, `cand_ptr`, `uid`, `join_key`, `c68`, `c78`, `c6c`, plus `pre_dp` and `cur_20` on enter, or `dp_20`, `predec`, `pre_dp` on leave. A slot that could not be read carries `error`. |
| `best_slot`, `best_idx` | leave only: the end of the best path |
| `chosen_path` | leave only: the path the hook walked back from there |

The gate's PATH UID stage walks `predec` back from the last slot's best
candidate itself rather than trusting `chosen_path`.

## anchor_components

One per call to the anchor cost driver `FUN_08e8ce60`
(`anchor_components_hook.js`).

`frame`: `n_call`, `type` (2 syllable, 4 word), `first_hp`, `last_hp`,
`anchor_slot`, `net`, `w_3c`, `voice_d0_gate`, `voice_cc_gate`, `events` (the
candidate's cost at each component's entry, so each component is a
difference), `n_kept`, `final_cands`. `stats`: the hook's call counters.

## ccos_apply

One per call to `FUN_08e8adc0`, the `ccos` context-cost reduction
(`ccos_apply_hook.js`); inputs at entry, survivors at leave.

```json
{"type": "ccos_apply", "n_call": 42, "type_arg": 4, "first_hp": 2, "last_hp": 5,
 "group_idx": 0, "cklx_match_idx": 1, "n_input": 87, "n_kept": 23,
 "cost_w_44": 0.5, "anchor_max_syl": 0.7, "anchor_slope_syl": 0.005,
 "anchor_max_word": 0.7, "anchor_slope_word": 0.005,
 "cands": [{"idx": 0, "cost": 0.012345, "s_first_uid": 26214, "s_last_uid": 26217}, ...]}
```

`type_arg` is 2 (syllable) or 4 (word). `cost` is the reduction applied to the
candidate: `(cell_a + cell_b + cell_c + cell_d) * cost_w_44` on an hp-class
match, `10000.0` on a mismatch (the histogram prune usually drops those).
`s_first_uid` / `s_last_uid` are the candidate pair's end units (-1 if
unreadable), resolved as:

```
pair_idx   = match_list[cand.idx]          // match_list = *(int*)(voice+0x9c[group_idx*0x1c+0x18] + cklx_match_idx*0xc + 8)
pair_entry = pair_table + pair_idx * 0xc   // pair_table = *(int*)(voice+0x98 + group_idx*4)
s_first    = *(int*)(pair_entry + 4)
s_last     = *(int*)(pair_entry + 8)
```

## Older capture types

Hooks retired or kept only for the captures they already made:

- `hash_probe` (`hash_lookup_hook.js`, retired: it hooked inside the Viterbi
  loop): one per join-table probe, `n`, `uid_left`, `uid_right`, `esi` (hex),
  `stored`, `hit`, `cost` (null on a miss). Ground truth for
  `spfy/src/usel/hash.c`.
- `prsl_lookup` (`prsl_lookup_hook.js`): once per utterance, raw `args`
  registers and stack slots and `retval`.
- `fe_tokens` (`fe_token_hook.js`): raw `probe` of the USel orchestrator entry
  (`call`, `ecx`, `stack`, hex `blocks`).
- `fe_tree` (`fe_tree_hook.js`): once per utterance, the FE's relation heads
  (`relations`: name to pointer) and every item (`irs`: `rel`, `ir`, `shared`,
  `relhdr`, `next`, `prev`, `parent`, `daughter`, `feat`), with `n_call`,
  `utt_ptr`, `n_irs`.

Other hooks in `viz/frida_hooks/` write their own one-off record types; read the
hook before using its output.
