# crsmara_syl_a + PRSL BACKOFF (+ optionally the per-key S4 budget).
#
# The measurement that named backoff (2026-08-18): jill and tom reach their
# EXACT preselection group on 100.00% of slots across the three demo texts,
# felix 99.3%. We reached it on 97.98 / 86.52 / 81.18%. A slot served by a
# fallback rung gets candidates whose context is unrelated to the slot's, so
# their prsl key cannot satisfy the family relation S4 builds `hash` from, and
# every join touching one misses at MISSING_JOIN_COST 1000 against a hit's ~1.
#
# -Fill N      --prsl-backoff N: fill every enumerable key that has NO exact
#              group with N units of the right centre phone. Additive only.
# -KPerKey M   --k-per-key M: cache M partners per (right unit, KEY) instead
#              of one K-best heap over the union of all its keys. Backoff
#              widens the relation 468 -> 2,479, so a flat K spends the whole
#              budget on one context; the vendors store ~1.87 (jill) / 2.0
#              (tom) per listing.
# -KBest C     per-unit ceiling. With -KPerKey this should be LOOSE -- it
#              exists so a unit listed in thousands of groups cannot eat the
#              table (jill's largest row is 416).
#
# ⛔ THE ACCENT IS THE GATE. crsmara_syl_a measures +7.71 st on "the NAtional
# weather service" and five arms have been rejected for dropping it to ~+4.
# -Gate all|bigram   WHICH keys get a backoff group. `all` fills every
#              enumerable key (97.8% of the 194,672-key space). `bigram` fills
#              only keys where both halves occur in our own units -- 35.6%
#              here, against the vendors' own 39.6 (jill) / 39.2 (tom)%.
# -Flat        which TextGrid dir the units are cut from. The gap-batch dir
#              carries the same 1,348 TextGrids byte-identical plus 460 new
#              ones, so pointing here is a one-variable change.
param([int]$Fill = 12, [int]$KPerKey = 0, [int]$KBest = 12,
      [string]$Tag = "bo", [string]$F0 = "absent", [string]$Gate = "bigram",
      [switch]$JoinF0, [string[]]$Extra = @(),
      [string]$Flat = "/home/wags/ctmp/donnast2_tg8_arpacanon_flat_ob",
      [string]$Wav  = "/home/wags/Documents/Speechify/reveng/en-US/donnast2/output/audio",
      [string]$Drop = "/home/wags/ctmp/truncated_transcripts.txt")
$ErrorActionPreference = "Stop"
$B    = "/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_vb_build"
$V    = "/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_vb_verify"
$E    = "/home/wags/Documents/Speechify/en-US"
$WAV  = $Wav
$FLAT = $Flat
$OUT  = "/home/wags/ctmp/crsmara_$Tag"

New-Item -ItemType Directory -Force $OUT | Out-Null
# ⛔ Delete the logs first: a wait loop grepping a STALE verify.log returns
# instantly and whatever runs next races the rebuild.
Remove-Item -Force -ErrorAction SilentlyContinue "$OUT/verify.log", "$OUT/build.log"

# ⛔ NOT $extra. PowerShell variable names are CASE-INSENSITIVE, so `$extra`
# and the `-Extra` parameter are one variable: `$extra = @()` silently wiped
# whatever the caller passed, and `$extra += $Extra` then appended the list to
# itself. The build succeeded, reported nothing, and produced a voice that had
# ignored every flag it was given.
$opt = @()
if ($Fill    -gt 0) { $opt += @("--prsl-backoff", "$Fill") }
if ($KPerKey -gt 0) { $opt += @("--k-per-key", "$KPerKey") }
$opt += @("--prsl-gate", $Gate)   # always explicit: the C default moved
# Measured edge pitch into the S4 K-best ranking. The STORED f0 bytes stay 0,
# so the f0 target cost never engages and the accent is not at risk from this.
if ($JoinF0) { $opt += @("--join-f0") }
if ($Extra.Count) { $opt += $Extra }
# ⛔ Echo them. A flag that never reached the exe produces a build that
# succeeds and reports nothing about the thing it was asked to do; that cost a
# full rebuild once.
Write-Output ("  extras: " + ($opt -join " "))

& $B --voice crsmara `
    --wav-dir $WAV --tg-dir $FLAT --out-dir $OUT `
    --template-vin "$E/jill/jill.vin" --template-vdb "$E/jill/jill8.vdb" `
    --vcf "$E/jill/jill.vcf" `
    --rvc-policy prefer-real --syn-anchors word `
    --dur-floor-pct 10.0 --dur-ceil-pct 99.0 `
    --f0 $F0 `
    --k-best $KBest @opt `
    --gate-words "/home/wags/ctmp/gate_rare_both.txt" --gate-sole keep `
    --drop $Drop `
    *> "$OUT/build.log"
Write-Output "$OUT (fill=$Fill kpk=$KPerKey kbest=$KBest) exit=$LASTEXITCODE"
Select-String -Path "$OUT/build.log" `
    -Pattern "prsl:|backoff:|domain |rows,|candidate joins" |
    ForEach-Object { "  " + $_.Line }
& $V --vin "$OUT/crsmara.vin" --vdb "$OUT/crsmara8.vdb" --expect-clean `
    *> "$OUT/verify.log"
Select-String -Path "$OUT/verify.log" -Pattern "passed" |
    Select-Object -Last 1 | ForEach-Object { "  " + $_.Line }
Write-Output ("  vin md5 {0}" -f (Get-FileHash "$OUT/crsmara.vin" -Algorithm MD5).Hash.Substring(0,16))


