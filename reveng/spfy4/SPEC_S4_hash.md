# S4 — `hash`: the join-cost table

The largest artefact in a voice: **22.1 MB of Tom, 21.0 MB of Jill** — around
two thirds of the container. When this notebook was opened nothing generated it
(`vb_hashio` / `vb_hash_apply` / `vb_hash_diag` only read and patch), and a
voice built from a new corpus carried the base voice's join costs. By the end of
2026-08-16 S4 was generative: `spfy/src/usel/hash_build.c` packs the table,
`spfy/src/vb/edge_frames.c` and `spfy/src/vb/join_cost.c` compute the costs, and
`spfy_vb_hashgen` / `spfy_vb_build` emit it (see "Build status" and "S4
implemented and calibrated" below, and `spfy/src/vb/README.md`). The sections
are dated entries, kept in the order they were written.

Festival origin: `acost:build_disttabs` → `disttabs/<utype>.disttab`.

## Container layout

`hash` is itself a RIFF chunk sequence (read by `spfy/src/usel/hash.c`):

```
head :  u32 n_rows
        u32 n_cells
rows :  u32 row_offset[n_rows]           /* n_rows * 4 bytes */
cell :  u32 key  [n_cells]               /* n_cells * 4 bytes */
        f32 cost [n_cells]               /* n_cells * 4 bytes, immediately after */
```

`cell` is **two parallel arrays in one chunk**, not an array of pairs. Size is
exactly `n_cells * 8`.

## Addressing

This is a **row-displacement table** (open-addressed via per-row offsets), not
a hash in the usual sense:

```c
idx = rows[uid_right] + uid_left;
if (idx >= n_cells)          -> miss
if (key[idx] != uid_right)   -> miss          /* the verification key */
cost = cost[idx];
```

Two consequences a generator must respect:

- **The key stored is `uid_right`, not `uid_left`.** (Corrected in-tree
  2026-05-05; earlier notes had it backwards.)
- **`rows[r] == 0` is not a miss marker.** An empty row simply gets
  displacement 0, and its cells fail the key check. 68.2% of Jill's rows are 0.

## Empty-cell convention (measured, both voices)

```
key  == 0xFFFFFFFF
cost == -1.0f          (exactly; 1 distinct dead value across 739,320 cells)
```

## Measured shape

| | jill.vin | tom.vin |
|---|---|---|
| units (`cnts[2]`) | 185,475 | 169,579 |
| `n_rows` | 560,534 | 692,190 |
| `n_rows` / units | 3.0222 | **4.0818** |
| `n_cells` | 2,620,119 | 2,416,481 |
| live cells | 1,880,799 (71.8%) | 1,621,241 (67.1%) |
| dead cells | 739,320 | 795,240 |
| distinct `rows[]` values | 141,644 | — |
| cost range (live) | 0.0 … 15.9375 | — |
| cost == 0.0 (live) | 169,151 (9.0%) | — |

Costs are **not quantised** — 1,238,802 distinct live values in Jill.

⚠ The `n_rows`/units ratio is **not a constant** (3.02 vs 4.08). `n_rows` is the
size of the `uid_right` domain under that voice's uid numbering, so it must be
derived from the uid space, never assumed as a multiple of the unit count. See
`project_compaction_anchor_uid_arithmetic` for why uid arithmetic is load-bearing.

## Model VERIFIED against jill.vin

Inverting the addressing rule over every live cell — `r = key[i]`,
`l = i - rows[r]` — closes the structure with no residue:

```
live cells                      1,880,799
keys all within [0, n_rows)     yes
derived left uid range          0 .. 185,473        (units = 185,475)
any l < 0                       none
any l >= units                  none
rows with >= 1 live cell        178,693  of 560,534   (31.9%)
cells per live row              min 1, max 416, mean 10.5
sum of per-row counts == live   yes
```

No overlaps, no orphans, every cell attributable to exactly one row. `hash` is a
sparse map `uid_right -> {uid_left: cost}` with **178,693 populated right-units
averaging 10.5 admissible left-neighbours each** — a small candidate set, which
is what you would expect if the domain is preselection-derived rather than
acoustic.

## The generation problem, decomposed

Three separable sub-problems. Only the third is research.

**(a) Domain — which pairs get a cell.** 1.88 M live cells against
185,475 units is 1.0e-4 of the full pair space, so the table is a *sparse
selection*, not an exhaustive matrix. The selection rule is the open question
and is almost certainly tied to `prsl` admission (S5): a pair is worth caching
only if preselection can ever put those two units adjacent. **Deriving the rule
from Jill is a bounded experiment**: take the live (uid_left, uid_right) set and
test it against the S5 admission relation.

**(b) Packing — mechanical.** Choosing `rows[]` so that no two rows' occupied
cells collide is the classic **row-displacement / first-fit-decreasing**
problem:

```
sort rows by descending occupancy
for each row r:
    find the smallest d such that for every left uid l in row r,
        cell d + l is free
    rows[r] = d ; mark those cells occupied ; key[d+l] = r
fill every unclaimed cell with (key = 0xFFFFFFFF, cost = -1.0f)
```

Vendor fill is 67–72%, which is what first-fit-decreasing lands on naturally,
so there is no evidence of a cleverer packer to reverse-engineer.

**(c) Cost function — MEASURED to be genuinely acoustic (2026-08-16).**

Tested the 1,711,648 non-zero costs against every field already in the unit
table. Nothing predicts them:

```
R^2 of stored cost against
  |f0_end(l) - f0_start(r)|          0.0291      f0_end(l)              0.0653
  (f0_end(l) - f0_start(r))^2        0.0294      f0_start(r)            0.0568
  |f0_mid(l)  - f0_mid(r)|           0.0438      |f0_ctx(l)-f0_ctx(r)|  0.0075
  |dur(l) - dur(r)|                  0.0000      same phone_center      0.0244
  phone_center(r)                    0.0014      half(l)*2+half(r)      0.0026

restricted to pairs where both endpoints are voiced (840,806 pairs):
  |f0_end(l) - f0_start(r)|          0.0003
  (f0_end(l) - f0_start(r))^2        0.0000

within-(phone_l, phone_r) cost sd    0.8127   vs overall sd  0.8066
```

The f0 result is the informative one: `project_f0_bytes_gate_the_join_cost`
established that zeroing the f0 bytes kills the engine's F0-edge join cost, so
they are *consumed* somewhere — but they do not predict the cached value, and on
voiced-voiced pairs the relationship is nil. Phone identity explains no variance
either (within-class sd == overall sd).

So the cached cost is **waveform-derived**: a spectral boundary distance, which
is what one expects of the precomputed analogue of the `edgeFrames` path.
Generating it requires an acoustic pass over the VDB; no shortcut exists.

Distribution (jill, non-zero costs) — note the gap, which is structural:

```
p0 0.2826   p1 0.6992   p5 0.9134   p25 1.3552   p50 1.7721
p75 2.3025  p95 3.4237  p99 4.5758  p100 15.9375   distinct 1,238,801
```

Cost is either **exactly 0** (natural continuation, 9.0%) or **>= 0.283**. There
are no small non-zero values.

### What actually has to be reproduced: the scale, not the formula

jill.vcf:

```
tts.voiceCfg.JOIN_COST_OFFSET   .15
tts.voiceCfg.JOIN_COST_WEIGHT   1.75
tts.voiceCfg.use_joincache      1
tts.voiceCfg.use_edgeframes     0
```

Those weights, and `MISSING_JOIN_COST`, are tuned against the distribution
above.

> ⛔⛔ **THE PARAGRAPH THAT USED TO BE HERE WAS WRONG.** It read:
>
> > Selection is insensitive to the exact metric but sensitive to its SCALE.
> > A generated cost should be calibrated so its distribution matches the
> > vendor's (zero for continuations, floor ~0.28, median ~1.77, cap ~16),
> > rather than chasing the vendor's exact formula.
>
> It was **REFUTED by measurement on 2026-08-16**, and it had been steering S4
> away from the one thing that mattered. See "What the cost is actually worth"
> below: a scale-calibrated 12-MFCC cost changes **21.2% of the units the
> engine picks** and leaves **0 of 15** renders byte-identical — worse than
> using **no cost information at all** (17.1%).
>
> Its evidence was Exp 65 (March 2026; summarised in `reveng/HISTORY.md`):
> substituting a 12-dim MFCC boundary distance through
> a Frida code cave produced "byte-for-byte identical output". That experiment
> **never demonstrated it could detect a change**. A result of "no difference"
> from a harness with no positive control is not evidence of no difference.
> The replacement harness carries
> both: a no-op arm that reproduces the vendor exactly (0 differing slots,
> 15/15 byte-identical) and floor arms that move picks by 17–27%.

### Where Ghidra DOES have a target

Correcting the earlier note: disassembly is redundant for the *domain*, but not
for the *cost*. The `edgeFrames` path computes this same quantity at runtime,
and unlike the packer that code **shipped** — `SWIttsUSel.dll` carries
`load_edge_frames()`, `edgeFramesNumUnits`, `Mismatched unit count in edge
frames file`, and `*** Using edge frames for joincost ***`. No voice we have
ships an edge-frames file, but the scorer that consumes one is right there in
the binary. That is the one remaining piece of S4 that disassembly could hand
over exactly, and it is worth a session.

So the honest framing: getting (a) and (b) right makes S4 **generative**, which
is what removes the base voice from the build. Getting (c) "better" is a
separate question, and the existing evidence says it is not where quality lives.

## Build status (2026-08-16)

`spfy/src/usel/hash_build.{c,h}` packs a pair set into the table; `spfy_hash_roundtrip`
extracts a shipped voice's pair set by inverting the addressing rule, repacks it,
and checks both semantics and bytes.

```
                       jill.vin                  tom.vin
pairs recovered        1,880,799 (0 unattrib.)   1,621,241 (0 unattrib.)
non-empty rows         178,693 / 560,534         160,542 / 692,190
pairs resolving        1,880,799 / 1,880,799     1,621,241 / 1,621,241
wrong cost             0                         0
ghost cells            0                         0
RESULT                 SEMANTIC PASS             SEMANTIC PASS
```

**The format is closed and generative.** Every pair round-trips through an
independently built table with the right cost, and no cell resolves that should
not. Sub-problems (a-domain-recovery) and (b-packing) are done for the
self-rebuild case.

**The vendor's packing policy is NOT recovered.**

```
                       n_cells      fill     non-empty rows[] identical
jill vendor            2,620,119    71.8%    —
  ours, ffd            4,805,978    39.1%    33 / 178,693   (0.02%)
  ours, row order      7,046,046    26.7%    134 / 178,693  (0.07%)
tom  vendor            2,416,481    67.1%    —
  ours, ffd            3,619,646    44.8%    35 / 160,542   (0.02%)
  ours, row order      5,454,733    29.7%    111 / 160,542  (0.07%)
```

Neither ordering is theirs, and the density gap is real: our `hash` chunk is
**40.7 MB against their 23.2 MB** for Jill. That is a ~17 MB penalty on every
voice, which matters given `vb_compact` exists to claw back single-digit MiB.

### Why the gap, and why the first attempt exploded

Row geometry is hostile: mean row size **10.5** but mean span **94,886** cells
(median 114,527); only 23.2% of rows are contiguous, and mean density inside a
row's own span is 0.232. So a row is ~10 cells scattered across ~114k positions.

First-fit-decreasing is cheap at both extremes and expensive in the middle: the
largest rows go into a nearly empty table (~1 probe), the smallest into a nearly
full one but needing almost no free cells (~1/(1-fill) probes). Mid-size rows
need O(1/(1-fill)^(n-1)) probes — thousands.

Two failure modes were measured and fixed:

1. **Probe budget 512** pushed most mid-size rows into an append-at-high-water
   fallback. Because a row spans ~114k cells, each append advanced the
   high-water mark by the whole span, and the table grew to **134M cells
   (537 MB)** before allocation failed.
2. **Raising the budget to 65,536 did not help on its own.** The probe starts at
   the row's floor and walks free cells; 65,536 free cells is roughly 10% of a
   2M-cell table at 72% fill, so the probe never reaches the sparse frontier —
   it runs out of budget in dense territory, having never been close to a fit.

The fix is a shared frontier cursor: on budget exhaustion, advance the cursor to
just behind the high-water mark and retry there, where cells are free and the
probe succeeds at once. That produces a valid table in 8-10 s at 39-45% fill.

### (a) Domain — MEASURED against S5 (2026-08-16)

`uid_right` is a **unit index**, not a separate space: all 178,693 used values are
`< units`, max = `units - 1`. `n_rows = 560,534` is therefore **pure padding** —
375,059 dead rows, 1.5 MB of zeros. A generator can set `n_rows = units`.

Hypotheses tested against jill's 1,880,799 pairs:

| | verdict |
|---|---|
| **H1** class-determined (hp_class pair) | **REFUTED** — 6,753 of 8,464 class pairs present, but mean coverage within them is **0.0001**; nothing above 0.026 |
| **H2** symmetric | **REFUTED** — `(r,l)` present for 8 of 200,000 sampled (0.004%). The relation is directional |
| **H3** within-recording adjacency | **EXACT SUB-RULE**, see below |
| **H8** endpoints are prsl candidates | **CONFIRMED at 99.4%** |

**H3 is an exact bijection.** Pairs with `r == l+1` (natural continuation in the
source recording): **169,151**. Pairs with `cost == 0`: **169,151**. Pairs that
are both: **169,151**. So

```
cost == 0   <=>   r == l + 1
```

Every natural continuation is cached at zero cost, and nothing else is zero.
That is 9.0% of the table and it is free to generate — it falls straight out of
the unit table with no acoustic computation at all.

**H8 gives the rest.** Of the 1,711,648 non-consecutive pairs, **99.6% have the
left unit in the prsl candidate set, 99.8% the right, and 99.4% both.** The
domain is preselection-derived, as suspected.

So the rule is:

```
domain = { (l, l+1) : natural continuations }              cost 0, 9.0%
       U { (l, r)   : l, r both prsl candidates
                      AND the pair is adjacency-compatible } cost measured, 91.0%
```

The residual is the adjacency-compatibility restriction — the pair set is far
smaller than the full prsl x prsl cross-product, because the Viterbi can only
put two candidates adjacent when the left unit's right context matches the right
unit's class. That logic already exists in-tree as `spfy/src/usel/build_graph.c`.

#### ⛔ What "adjacency-compatible" actually means (CORRECTED 2026-08-16)

This section previously spelled the restriction as *"a slot keyed (L,C,R) is
followed by one keyed (C,R,\*)"* — the key read as a **sliding window**. It is
not a window. A unit's key is the **triphone replicated at that unit's own
half-parity**, `(2a+h, 2p+h, 2b+h)`.

Building the domain from the window rule produced a table that hit **0 of
601,768** DP lookups on `donnacs4`, where tom hits 8.65% and jill 6.41%. Worse,
it made every downstream reading inert: K=1 vs K=24 (a 12.5× domain change),
`--const-cost 1` vs `900`, and const vs computed cost all rendered
**byte-identical audio on 12/12 lines**.

Measured off `SPFY_JOIN_DUMP` over 467,844 distinct requested pairs, the DP asks
for exactly two families:

| family | share | relation |
|---|---|---|
| even → odd | 40.49% | `C_r == C_l + 1` (100% of the family; `key_r - key_l == +10101` for 89%) |
| odd → even | 59.51% | `C_r == R_l - 1` and `L_r == C_l - 1` (~96% each) |

which is plain half-phone concatenation: `L(P) → R(P)`, then `R(P) → L(Q)`.
Festival's `clunits` builds its candidate lists the same way, and its
`optimal_couple()` returns `0.0` when `u1->prev_unit == u0` — the vendors'
`cost == 0 ⟺ r == l+1` under another name.

After correcting the rule, hit rate went 0.00% → **0.75 / 4.05 / 7.47 / 12.91%**
at K = 1 / 6 / 12 / 24, and selection moves with the table. K=12 sits inside the
vendor band.

⚠ Two instrument notes that cost a full measurement cycle each:

- `paired_cross` in `spfy_synth`'s summary line counts adjacent slots sharing a
  `phone_center` across different `file_idx` (`spfy_synth.c:6113`). It never
  touches the hash and **cannot judge a join table**.
- Take the half from the **key's parity**, never `uid & 1`. On tom, 3,390 of
  6,849 recordings start at an odd uid, so `spfy_dump_voice --index`'s `side`
  column is wrong past the first misalignment. A crosstab built on it reported
  "60% of the vendor domain is unreachable" — pure artefact, withdrawn.

### The open question

The vendor reached 71.8% on this geometry. Brute-force first-fit at that density
costs ~1/(0.282)^9 ≈ 70,000 probes for a mean-size row, and there are 178,693 of
them — implausible on 2003 hardware. So they either had a placement policy we
have not identified, or a different admission rule that makes rows less sparse.

Worth noting the two are linked: if (a) — the domain rule — turns out to make
rows *clustered* rather than scattered, the packing problem becomes easy and the
density gap closes by itself.

Now that (a) is measured, that escape route is **closed**: the domain is
prsl-derived and prsl candidates for a context are scattered across the whole
corpus, which is exactly why rows span ~114k cells. The sparsity is intrinsic to
the domain, not an artefact of how we recovered it. So the density gap really is
a packing-policy question.

### Can Ghidra settle it?

**For the packer: no, and not for want of trying.** The packing policy lived in
the offline voice compiler, which never shipped. The RIFF *container* writer
survived in `SWIttsEngineUtil.dll` only because `ttsEngine/src/util` was linked
by both the runtime and the tool; its full export list is RIFF reader/writer,
`MD5*`, `SWIttsAudioCvt*`, base64 and `myMem*`. There is no hash builder in any
shipped binary. Disassembly cannot recover code that was never distributed.

**For the domain: yes in principle, but it is now redundant.** The runtime
decides when to consult the cache (`*** Using join cache for joincost ***` vs
`*** Using edge frames for joincost ***`, and `MISSING_JOIN_COST` when a lookup
misses), so disassembling the lookup call sites in `SWIttsUSel.dll` would bound
the domain from the consumer side. But H3 and H8 above answer that empirically,
and the adjacency rule is already reimplemented in `spfy/src/usel/build_graph.c`.

The honest summary: the remaining S4 unknown is a *policy the vendor chose*, not
a *format we failed to read*, and policies leave no trace in a reader.

## Status and remaining order

1. ~~Extract jill's live pair set and test it against S5 admission~~ — **done**,
   see "(a) Domain". `cost == 0 <=> r == l+1` exactly; 99.4% of the remainder
   have both endpoints in the prsl candidate set.
2. ~~Implement the packer and round-trip a voice's own pair set~~ — **done**,
   `spfy_hash_roundtrip`, SEMANTIC PASS on jill and tom. Byte-identity not
   achieved: the vendor's placement order is not FFD or row order, and our fill
   is 39-45% against their 67-72%.
3. **Next: the cost.** Two routes, and they are complementary —
   - disassemble the `edgeFrames` scorer in `SWIttsUSel.dll` for the exact
     formula (see above), and
   - independently, implement a calibrated spectral boundary distance over the
     VDB and check its distribution against the table above.
   Route two is sufficient to make S4 generative; route one tells us how close
   we got.
4. Density is a separate, lower-priority question: it costs ~17 MB per voice and
   nothing else.

---

## The join cost formula (RECOVERED from SWIttsUSel.dll, 2026-08-16)

Image base `0x08e80000`. The `edgeFrames` scorer shipped even though no voice
ships an edge-frames file, so the runtime carries the exact computation the
offline builder precomputed into `hash`.

| function | role |
|---|---|
| `FUN_08e82670` | `load_edge_frames()` — reads frames, derives `joinweights` |
| `FUN_08e8c440` | the per-frame-pair distance **kernel** |
| `FUN_08e8d3a0` | 3-point boundary distance, voicing-class weighting path |
| `FUN_08e8d420` | same, per-node weight/offset override path |
| `FUN_08e8ed20` | join-cost dispatcher (picks V0/V1/V2 weights) |
| `FUN_08e8edd0` | `USelGraph::Viterbi` (edge-frames) |
| `FUN_08e8b620` | `USelGraph::ViterbiWithJoinCache` (hash) |

### Edge-frame storage

`load_edge_frames` fills, on the usel database object:

```
+0x88  dim        floats per frame
+0x8c  joinweights[dim]
+0x90  frame table: 2 pointers per unit -- [uid*8] = start-edge frame,
                                          [uid*8+4] = end-edge frame
+0x30  num_units
```

### The kernel — `FUN_08e8c440(weights, dim)` over frames X, Y

```c
d = 0;
if (X[0] > T && Y[0] > T)                    /* T = DAT_08e9852c */
    d = fabsf(X[0] - Y[0]) * w[0];           /* dim 0: ABSOLUTE difference */
for (k = 1; k < dim; ++k)
    d += (X[k] - Y[k]) * (X[k] - Y[k]) * w[k];   /* dims >=1: SQUARED */
return d;
```

Dimension 0 is special in three ways — absolute rather than squared, gated on
both frames exceeding a threshold, and counted separately during weight
derivation with an unvoiced sentinel. **Dimension 0 is F0.** That is what
`project_f0_bytes_gate_the_join_cost` was seeing from the outside.

**Dimension 1 is dead.** `load_edge_frames` computes `joinweights[1]`, logs it,
then immediately stores 0 over it and logs `joinweights[1] = *DISABLED*`. Its
contribution is identically zero in every shipped voice.

### Weight derivation (inverse standard deviation)

Accumulating sum and sum-of-squares over all `2*num_units` frames per dimension:

```
w[0]    = sqrt(N0 / SS0) * K0      N0 = 2*num_units - n_unvoiced
w[1]    = 0                        (computed, then explicitly disabled)
w[k>=2] = sqrt(2*num_units / SSk) / (2*dim - 4)
```

`SS` is the sum of squared deviations, so `sqrt(N/SS) = 1/sd`. Every dimension is
inverse-SD normalised; dims >= 2 are additionally divided by `(2*dim - 4)` so the
spectral block contributes a bounded share regardless of `dim`.

### The 3-point boundary distance — `FUN_08e8d3a0(db, right_uid, left_uid)`

From the disassembly (fastcall: ECX=db, EDX=right, stack=left):

```
raw = kernel( end(left),  end(right - 1) )        /* left's end vs what
                                                     naturally precedes right */
    + kernel( end(left),  start(right) )  * 2     /* the actual seam, DOUBLED */
    + kernel( ... )                               /* third, symmetric term */
```

⚠ The third call's operands could not be pinned from this listing alone —
register liveness across the `cdecl` calls is ambiguous in the decompile. The
first two are certain, and the `FADD ST0,ST0` doubling the seam term is explicit
at `08e8d3ea`.

### Affine mapping by voicing class

`FUN_08e8ed20` selects `(weight, offset)` from the voicing of the two phones,
read from the phone table byte at `+0x13` of a `0x18`-stride record:

```
neither voiced -> (db+0x68, db+0x6c)   = V0_JCW, V0_JCO
one voiced     -> (db+0x70, db+0x74)   = V1_JCW, V1_JCO
both voiced    -> (db+0x78, db+0x7c)   = V2_JCW, V2_JCO

cost = raw * JCW + JCO
```

### What the cache stores — CONFIRMED post-weighting

`ViterbiWithJoinCache` at `08e8b7e2`:

```asm
MOV  ESI, [ESP+0x40]              ; row base
CMP  dword ptr [ESI+EAX*8], EBX   ; key[base+left] == uid_right ?
JNZ  miss
FLD  dword ptr [ESI+EAX*8+4]      ; HIT: load the cached cost
JMP  accumulate                   ; -> FADDP.  NO multiply, NO add.
```

The cached value is accumulated **directly**. No weight, no offset. On a miss the
path loads `MISSING_JOIN_COST` from config (`[cfg+0x84]`).

So the offline builder stored the *final* cost:

```
cached(l, r) = 0                                    if r == l + 1
             = raw(l, r) * JOIN_COST_WEIGHT + JOIN_COST_OFFSET   otherwise
```

**Self-consistency check.** jill has `JOIN_COST_WEIGHT 1.75`,
`JOIN_COST_OFFSET .15`. The measured minimum non-zero cached cost is **0.2826**,
which is `> 0.15` exactly as `raw*1.75 + 0.15` with `raw > 0` requires, and the
natural-continuation entries are a hard `0` that bypasses the affine map
entirely. The measured distribution and the recovered formula agree.

Note also the in-memory layout differs from disk: the loader **interleaves** the
two parallel on-disk arrays into 8-byte `(key, cost)` pairs, which is why the
lookup indexes `[base + left*8]` and `[base + left*8 + 4]`.

### Consequence for S4 generation

Generating `hash` now requires only:

1. `raw` from edge frames we compute ourselves (F0 in dim 0 with an unvoiced
   sentinel, dim 1 unused, spectral in dims >= 2), inverse-SD normalised over
   the corpus exactly as `load_edge_frames` does;
2. the affine map with the voice's own `JOIN_COST_WEIGHT` / `JOIN_COST_OFFSET`;
3. a hard `0` for natural continuations.

The one remaining free choice is **what goes in dims >= 2** — the vendor's
spectral representation is not recoverable from the reader, since the reader only
consumes floats. Per Exp 65 that choice is not where quality lives; matching the
resulting distribution (floor ~0.28, median ~1.77, cap ~16) is what matters.
(Superseded: Exp 65 was refuted later the same day, see the note under "What
actually has to be reproduced" and "What the cost is actually worth, in PICKS".)

---

## S4 implemented and calibrated (2026-08-16)

`spfy/src/vb/edge_frames.{c,h}` builds the frames, `spfy/src/vb/join_cost.{c,h}` computes
the cost, `spfy_vb_joincost` calibrates against the voice's own cached table.

### Frame construction

Two frames per unit, `dim = 14`:

| dim | content | source |
|---|---|---|
| 0 | F0 at the edge | **the unit record's `f0_start` / `f0_end`** — no estimation needed, and `0` already means unvoiced, which is exactly the kernel's gate |
| 1 | dead | always 0; the vendor disables its weight |
| 2..13 | 12 MFCC | 32 ms Hamming window at the edge, pre-emphasis 0.97, 26 mel filters, DCT-II |

The `f0_start`/`f0_end` match is structural, not a convenience: `load_edge_frames`
stores exactly two frames per unit and the unit record carries exactly two edge
F0 values.

Resolution path: `unit.file_idx` -> `feat.entries[].name` ->
`spfy_vdb_lookup_by_name` -> record offset, then `local_pos * 8` samples in at
`dur_like * 8` long. On jill, **31 of 185,475 units (0.02%) fail to resolve**.

### Results on jill

```
joinweights: [0] 0.178598 (F0)   [1] 0.000000 (*DISABLED*)   [2..13] 0.041667
```

`0.041667 = 1/24 = 1/(2*dim - 4)` exactly, which is the weight formula
reproducing itself once the spectral block is at unit variance.

```
continuations: 169,151 -- of which the vendor stores exactly 0: 169,151 (100.0%)
```

An independent C-side reconfirmation of the `cost == 0 <=> r == l+1` bijection.

Distribution over the same 1,711,648 non-continuation pairs:

```
vendor   p0 0.2826  p25 1.3552  p50 1.7721  p75 2.3025  p99  4.5758  max  15.9375
ours     p0 0.4588  p25 3.5366  p50 4.8724  p75 6.4841  p99 12.0946  max 130.3126

median ratio ours/vendor       2.750
implied raw median   vendor 0.9269   ours 2.6985   (x2.91)
p99/p50 (scale-free) vendor 2.582    ours 2.482
raw scale to align medians     0.3435
```

### Reading

**Shape agrees to 4%** on `p99/p50`, which is scale-invariant. That is the
evidence the formula is right: a differently-built cost would not land within
4% of the vendor's spread by accident.

**Scale is a free gauge and always was.** The vendor's term is
`(dX)^2 / (sd_k * (2*dim - 4))`, so a term carries `~2*sd/(2*dim-4)` — it scales
*linearly* with the spectral features' own spread. Since the reader only ever
consumes floats, their representation, and therefore the absolute magnitude, is
unrecoverable. Raw MFCC log-energies put the median 14x high; normalising the
spectral block to unit variance brings that to 2.75x, and `spfy_jc_t.raw_scale`
carries the remainder as an explicit per-voice constant (0.3435 for jill).

⚠ The residual 2.91x on raw is suspiciously close to 3, and the 3-point
combination sums four kernel weights (2 + 1 + 1). The vendor's raw median of
0.9269 is close to the expectation of a *single* unit-variance kernel call. That
is consistent with the combination being an average rather than a sum — which is
exactly the term flagged as unpinned in the disassembly. Not asserted; recorded
because it is the first quantitative evidence bearing on it, and re-deriving it
later would cost another session.

### Status

S4 is **generative**. Domain, packing, container write and cost are all
implemented and tested; the only per-voice tuning left is `raw_scale`, which the
harness reports. The tail remains heavier than the vendor's (max 130 vs 15.9),
which is a separate question from the median and is worth a look if the ear ever
objects to a specific join.

### The 3-point combination — RESOLVED (2026-08-16)

The term flagged as unpinned is now derived, by tracking ESP through
`FUN_08e8d3a0` rather than trusting the decompile's register guesses.

Entry does `SUB ESP,8` then four pushes, so the caller's stack argument (the
LEFT uid) sits at `[ESP+0x1c]`, and `EDX` carries the RIGHT uid. Then:

```
08e8d3c5  MOV [ESP+0x14],EDI       ; save start(R)  -> scratch at ESP0-8
call 1    EAX=[ESI+L*8+4]=end(L)     EDI=[ESI+R*8-4]=end(R-1)
call 2    EAX=[ESI+L*8+4]=end(L)     EDI=[ESP+0x18] =start(R)
call 3    EAX=[ESI+L*8+8]=start(L+1) EDI= not reloaded = start(R)
```

At `08e8d3ec`, `[ESP+0x2c]` resolves to `ESP0+4` — the left uid — so
`[ESI+EDX*8+8]` is `rec[L+1].ptr0`. EDI surviving call 2 is sound: Ghidra names
it `unaff_EDI`, its term for a register read but provably unaffected.

```
raw = kernel( end(L),     end(R-1)   )        /* natural predecessor of R */
    + kernel( end(L),     start(R)   ) * 2    /* the seam */
    + kernel( start(L+1), start(R)   )        /* natural successor of L */
```

**It is a SUM.** The FPU trace is `2*r2`, `+r1`, spill, `+r3`; there is no
`FDIV` or `FMUL` anywhere in the function and the epilogue only unwinds
(`ADD ESP,0x18 / ADD ESP,8 / RET`). The "average rather than sum" hypothesis
raised by the 2.91x residual is **REFUTED** — the residual is entirely the
spectral gauge.

The `ptr0 = start-edge / ptr1 = end-edge` assignment is forced rather than
assumed: under the swap, call 1 would compare `start(L)` against `start(R-1)`,
which is meaningless, and call 2's seam would run backwards.

Third independent confirmation of the continuation rule: `USelGraph::Viterbi`
tests `piVar6[4] == *(int*)(iVar11+0xc) - 1`, i.e. `left == right - 1`, and
zeroes both cost components on that branch. The engine, the cached data, and
the builder all agree.

### ⛔ RETRACTED: "the spectral representation is absent from the evidence"

That claim was wrong, and the error is worth naming because it is the same one
the 2026-08-08 reset was called for.

It reasoned about the **reader**: the kernel consumes the frames as opaque
floats, therefore the representation is unrecoverable. But `hash` is not a
reader — it is **1,711,648 measurements of the vendor's own metric**, taken by
the vendor's builder. Once the 3-point combination is known, recovering the
representation is not a guess, it is a well-posed least-squares problem.

The supporting evidence was also an artefact. "Shape agrees to 4% on `p99/p50`"
compares two **sorted distributions**; it cannot distinguish the vendor's
features from any features with a similar spread. Measured PER PAIR, over the
identical population, the 12-MFCC build scores **pearson 0.379**, not the near
agreement the percentile match implied. An aggregate was read as evidence about
a per-item mechanism.

`spfy_vb_jcfit` is the instrument that does it properly.

---

## The spectral metric, FITTED rather than guessed (2026-08-16)

Any cepstral representation -- MFCC of any order, any DCT convention, any
liftering, any linear projection -- is a linear map `L` of the log filterbank.
So

```
sum_k w_k (Lx - Ly)_k^2  =  (dx)^T (L^T W L) (dx)  =  (dx)^T M (dx)
```

for a **single unknown symmetric M**. The vendor's choice of `L` and `W` is
therefore not a free parameter to be guessed: it is one quadratic form, and

```
unknowns      1 (w0) + 351 (M over 26 log-mel dims)  =  352
observations  1,711,648 cached costs
```

overdetermines it about 4,800x. `spfy_vb_jcfit --logmel --export` writes the
frames and the pair list; the fit is a 352x352 normal-equation solve.

### Controls, all through the identical code path

| control | held-out pearson | R^2 |
|---|---|---|
| **CEILING** — synthetic target built from a KNOWN `M` | **1.0000** | **1.0000** |
| **FLOOR** — the vendor's costs shuffled | 0.0004 | -0.64 |
| the vendor | **0.5603** | 0.17 |

The ceiling proves the machinery recovers a true metric exactly when one
exists; the floor proves 352 parameters buy nothing from noise. Neither number
was available when "shape agrees to 4%" was written. (`R^2` runs below `r^2`
because the design carries no intercept — the vendor's model has none.)

### Independent corroboration of the disassembly

**Addressing is correct.** Under centre anchoring the end-edge frame of unit
`l` and the start-edge frame of `l+1` are windows on the same sample whenever
`l+1` is the natural continuation, so they must come out bitwise identical.
**169,123 do, against the vendor's 169,151 natural continuations (99.98%)** —
a direct check of the `local_pos`/`dur_like` arithmetic that uses no vendor
cost data at all.

**The 3-point combination is confirmed by the cached values.** Under CENTRE
anchoring `end(R-1)` and `start(R)` are the *same frame*, which collapses the
vendor's sum to `4 * seam` and makes the extra points pure noise. Under EDGE
anchoring they are genuinely different and the structure should pay. It does:

```
                     3-point    seam only
edge anchoring        0.5473       0.4404      <- structure worth +0.107
centre anchoring      0.5623       0.5805      <- degenerate, as predicted
```

So the frames are **one-sided/edge-anchored** — `start(u)` looks forward into
the unit, `end(u)` looks back — and `FUN_08e8d3a0`'s three terms are
corroborated by data the disassembly never saw.

### The metric TRANSFERS between voices

Fitted on jill, evaluated on tom's independently built table, never seen:

```
fitted on jill ->   jill (held out) 0.5623    tom (never seen) 0.5470
fitted on tom  ->   tom  (held out) 0.5812    jill (never seen) 0.5082
```

Almost no drop across voices. The form is a property of the vendor's
**builder**, not of jill — which is what makes it usable on a new voice.

### What the ceiling is NOT

| axis | tested | verdict |
|---|---|---|
| window / anchor | 64…1024 samples, edge and centre | interior max at **256 (32 ms)**; not a boundary artefact |
| feature family | mel-family fit 0.5635 vs **LPC-cepstrum fit 0.5270** | LPC excluded; the mel family is the better one |
| mel resolution | 13 / 26 bands | 0.5369 / 0.5635 — resolution is not the binding constraint |
| front-end detail | pre-emphasis on/off, power vs magnitude | 0.5635 / 0.5633 / 0.5512 — the fit absorbs these |
| **audio provenance** | the VDB is 8 kHz u-law; the builder saw linear PCM | **excluded, see below** |

u-law delivers ~38 dB SNR. Recomputing the identical cost from audio degraded
by that much changes it by almost nothing:

```
added noise    r vs CLEAN
none              1.0000
38 dB SNR         0.9943     <- one extra generation of exactly our loss
30 dB SNR         0.9710
18 dB SNR         0.8542
12 dB SNR         0.7627     <- catastrophic, and STILL above 0.56
```

So the gap to the vendor is **structural, not a consequence of holding lossy
audio**. That closes off the most convenient excuse.

### Where this leaves S4

Fitting beats guessing by a wide margin and the result generalises:

```
hand-picked 12 MFCC, per pair          0.379  (edge)   0.433  (centre)
fitted quadratic form, held out        0.547  (edge)   0.562  (centre)
same form on a voice never fitted      0.547
```

Byte-identity is **still not demonstrated** — 0.56 is not 1.0. But the reason
has changed from "the evidence does not contain it" to "we have not closed the
remaining gap yet", and the gap is now bounded on every axis tested above.

---

## Pitch-synchronous framing — TESTED, and it is NOT the answer (2026-08-16)

Festival's join track is pitch-synchronous, which is where "dim 0 is F0" comes
from at all: `cl_maybe_fix_pitch_c0` overwrites coefficient 0 with
`1/(t(i)-t(i-1))`, the pitch-mark reciprocal. Implemented faithfully from
`sigpr_utt.cc` (window length `factor * local period`,
`DEFAULT_FRAME_FACTOR 2.0`, hamming, `window_start = pos - window_size/2`) and
`cldb.cc` (a unit's join coefficients run from `index(unit->start)` to
`index(unit->end)`, so the start frame is the first mark inside the unit and
the end frame the last).

```
fixed 256 centred                       0.5635
ps factor 2.0, epoch-centred            0.4090   <- Festival's own default
ps factor 3.0                           0.5078
ps factor 4.0                           0.5338
ps factor 6.0                           0.5700
```

Scores climb monotonically with `factor`, and at 6.0 the analysis length
(~258 samples at jill's 186 Hz median) has simply *become* the 256-sample fixed
window. **Window length is the operative variable; pitch synchrony is not.**
Festival's own channel 0 (`--pitch-f0`, `rate/period` in dim 0) makes it worse
still, 0.4090 -> 0.3445, consistent with the unit record's f0 bytes being a
positional code the engine genuinely consumes.

The tracker was verified before any of this was read: 91.7% of frames voiced,
F0 median 186 Hz (p05 119, p95 250), 141 distinct periods, 86 frames on the
unvoiced fallback. So this is a real negative result, not a dead detector.

⚠ The anti-phase CONTROL initially scored *above* the epoch-aligned arm, which
is backwards. That control was confounded — adding `per/2` shifts the window
later in absolute time as well as rotating glottal phase — and chasing it is
what found the result below. A control that comes out backwards is a finding,
not a nuisance.

## ⭐ The frames sit LATER than the unit boundary (2026-08-16)

Separating the two effects — window centre shifted by N *samples* versus by F
*local periods*, both at a fixed 256-sample length, with periods spanning
32–67 samples so the parameterisations decorrelate — showed the effect is a
**plain time offset**. The period-fraction curve is not periodic (φ=1.0 scores
0.6226 against φ=0.0's 0.5635), which glottal phase would require.

Sweeping each edge independently:

```
START edge only                    END edge only
  -64   0.5124                      -128   0.4948
   +0   0.5635                       -64   0.5197
  +64   0.6580                        +0   0.5635
 +128   0.6725  <- peak              +64   0.5959  <- peak
 +192   0.6039                      +128   0.5603
 +256   0.5476
```

**The start edge peaks at +128 samples, and that number is not free.** With a
256-sample window, centring at `start+128` makes the window exactly
`[start, start+256]` — opening at the unit boundary and looking forward into
the unit. That is precisely the edge-anchored `start(u)` the 3-point formula
implies, recovered independently from the cost data.

The end edge does **not** behave symmetrically: it peaks at `+64`
(`[end-64, end+192]`, mostly past the unit), where edge semantics predict
`-128` (0.4948). Unexplained, and worth chasing — the most likely reading is
that `dur_like` under-runs the unit's true acoustic extent.

Ceiling so far: **0.379 guessed -> 0.562 fitted -> 0.673 fitted + offset.**

---

## What the cost is actually worth, in PICKS (2026-08-16)

Correlation is not the currency. `spfy_vb_hashgen` rebuilds `hash` with
substituted costs over the vendor's own domain, the engine renders 15 texts
(6,070 emitted slots), and the measure is how many units the Viterbi picks
differently from the vendor arm.

```
arm         slots diff    % slots  texts changed  audio identical
vendor               0      0.00%           0/15          15/15   <- NO-OP CONTROL
const             1036     17.07%          15/15           0/15   <- no cost signal
mfcc              1288     21.22%          15/15           0/15   <- scale-calibrated guess
shuffle           1640     27.02%          15/15           0/15   <- actively wrong
```

Two results, and the second is the one that overturns the old guidance:

1. **The join cost matters.** Deleting it moves 17% of picks.
2. **A guessed metric is worse than no metric.** 21.2% against 17.1%. Being
   confidently wrong costs more than being silent, because a wrong cost
   actively pulls the DP toward bad joins whereas a flat one merely abstains.

### How good does it have to be?

Degrading the vendor's OWN costs to a target per-pair correlation — rank-mapped
back onto the vendor's exact marginal at every level, so only agreement varies
and never scale:

```
r achieved   % picks changed
   0.281          25.47%
   0.428          24.00%
   0.538          22.21%
   0.609          18.95%
   0.732          15.54%      <- below const
   0.838          12.55%
   0.945           8.68%
```

**The break-even against `const` (17.07%) sits at r ≈ 0.67.** Below that, a
metric is worse than not having one.

Note our structured metric beats the randomly-degraded curve at matched
agreement (21.22% at r≈0.43, against the curve's 24.00%): real errors are
correlated with the acoustics and are less damaging than random ones at the
same r. The curve is therefore a conservative guide, not an exact predictor.

### The fitted metric, measured the same way — it does NOT clear the bar

Not interpolated from the curve; built and rendered.

```
arm                r   % picks changed
const              -        17.07%     <- the bar
fit_self      0.6318        18.09%     <- M fitted on jill, applied to jill
fit_xfer      0.5215        20.10%     <- M fitted on TOM, applied to jill
guessed mfcc  ~0.43         21.22%
```

`fit_self` is not even available in practice — a new voice has no vendor table
to fit against — and it still loses to a constant. `fit_xfer` is the real
scenario for a new voice, and it loses by more.

Note also that the two offset corrections **do not stack**: start+128 alone
reaches 0.6725, but start+128 with end+64 falls back to 0.6318. The end-edge
offset is doing something other than what the start-edge offset does, which is
another reason to distrust the end-edge result until it is explained.

### Consequence — what to actually ship

The old advice, "calibrate the distribution and do not chase the formula", is
**exactly backwards**, and the correction is not "chase the formula harder"
either. As measured:

> **Ship a CONSTANT for the non-continuation pairs.** Nothing we can currently
> compute beats it, including a metric fitted directly against the target
> voice's own answers.

Which is less defeatist than it sounds, because `const` is not "no join cost".
It keeps the hard zero on natural continuations, so the policy it encodes is
*prefer to stay inside a recording, and otherwise be indifferent* — and the
domain rule still forbids every pair that has no cell. The single most
informative bit of the whole join cost is the continuation zero, and that one
is exact.

⚠ **17% of picks changing is not 17% worse.** The measure is distance from the
vendor's choices, which is a proxy for "right", and many swapped picks are
between near-equivalent units. Whether any of it is audible is a question for
the ear, not for this table — see [[feedback_byte_identity_is_vendor_only]].
On a voice with shallow candidate pools the join cost has less room to decide
anything at all, so the effect should be smaller there, not larger.

## S4 run on a voice of OURS — donnart (2026-08-16)

First application of the spine to a voice we built. `spfy_vb_hashgen
--fix-domain --rows-units --mode const` over donnart's own table.

### ⛔⛔ Our tables were leaking GHOST CELLS, and nothing reported it

(`vb_hash_pack.c` is the old packer in `reveng/spfy4/tools/voicebuild`,
superseded by `spfy/src/usel/hash_build.c` and `spfy_hash_pack` /
`spfy_vb_hashgen`; it is kept only as the record of this bug.)
`vb_hash_pack.c` never initialises its cell array, and an unwritten cell reads
back as key **0** — which is a valid `uid_right`. The cells that happen to fall
inside row 0's readable window therefore **resolve**: the engine returns their
cost, `0.0`, and gets a free join into unit 0. Measured on donnart:

```
n_cells                        9,668,472
live cells (key != 0xFFFFFFFF) 9,323,159   <- what the packer reports
  of which key == 0            5,299,150   <- uninitialised
REACHABLE (0 <= l < n_units)   4,220,859
  real pairs (key != 0)        4,024,009   <- what the packer was handed
  ⛔ ROW-0 GHOSTS                196,850   <- free joins into unit 0, cost 0.0
DEAD (no lookup can reach)     5,102,300   <- ~41 MB of a 78.7 MB chunk
```

196,850 distinct left units each acquired a cost-0 edge into one specific unit.
Both vendors are clean — jill and tom carry **0** dead and **0** ghost cells —
so the split is the control and the defect is entirely ours.

⚠ `spfy_hash_roundtrip` already caught half of this and the warning was not
read: it printed `unattributable=3,339,473` and `SEMANTIC FAIL` on donnart while
passing both vendors. Its criterion is also too loose — it rejects `l < 0` but
not `l >= n_units`, which is why it recovered 5.98 M "pairs" where only 4.22 M
resolve. Fixed in `spfy_vb_hashgen`; the roundtrip's own inversion still needs
the same tightening.

### The vendor invariant separates ghosts from real pairs with no heuristic

`cost == 0 ⟺ r == l + 1` is exact on both vendors. `uid_right == 0` can never
be a continuation — it would need `uid_left == -1` — so **every zero-cost
non-adjacent pair is definitionally not a real pair**. That one rule removes the
ghosts *and* the silent-boundary zeros (`vb_hash_cost`'s mean-removed band
distance scores two digitally silent windows at exactly 0, which its own header
flags) without needing to tell them apart.

`--fix-domain` applies it in both directions: drop every non-continuation zero,
then add back every genuine continuation at 0 using the engine's own same-rec
test (`unit[l+1].flag_b`, matching `dag_join_cb`).

```
dropped non-continuation zeros    199,504   (196,838 ghosts + 2,666 silent)
added continuations               304,919   (8,535 units lack flag_b)
-> domain                       4,326,274 pairs, 337,119 continuations (7.79%)
                                            jill 8.99%, tom 9.31%
```

### Result

Three arms, same units, same VDB, differing only in `hash`:

| arm | `hash` | n_cells | fill | S4 gate | slots moved vs donnart |
|---|---|---|---|---|---|
| `donnart` | 78.7 MB | 9,668,472 | 61.9%\* | **SEMANTIC FAIL** | — |
| `donnafix` | 60.7 MB | 7,417,121 | 58.3% | **SEMANTIC PASS** | 267 / 8,454 (3.16%) |
| `donnas4` | 60.7 MB | 7,417,121 | 58.3% | **SEMANTIC PASS** | 1,011 / 8,454 (11.96%) |

\* donnart's 61.9% is measured against cells that mostly cannot be read; its
real fill is 43.7%, and 19.2 bytes per reachable pair against jill's 11.1.

`donnafix` keeps the guessed spectral costs and fixes only the domain;
`donnas4` additionally ships the constant (0.9985, donnart's own
non-continuation median, so the *level* is held and only the *variance* moves).
Decomposed, the cost is the larger term:

```
donnart  -> donnafix     267 slots  (3.16%)   domain only
donnafix -> donnas4      864 slots (10.22%)   cost only
donnart  -> donnas4    1,011 slots (11.96%)   both
```

10.22% against jill's 17.07% for the same substitution, in the direction the
table above predicts: shallower candidate pools give the join cost less to
decide.

**Container: 100.5 MB → 82.4 MB**, i.e. 18.0 MB off the voice, with the S4 gate
going from FAIL to PASS.

⚠ **The constant is now a live knob and it was not before.** With every
non-continuation pair at one value, `c` no longer ranks joins against each
other — it sets only how strongly the DP prefers a natural continuation (0)
over a splice (`c`) over a miss (1000). `--const-cost` sweeps it. Nothing here
had been to the ear when this was written; the A/B reels (full, domain-only,
cost-only) were scratch files and no longer exist.
