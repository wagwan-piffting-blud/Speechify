# Build one px2 arm: pin the OpenMP thread count, then gate the result.
#
# S4 JOIN is -fopenmp and grabs every core by default. Three arms in parallel
# would ask for 3 x 24 threads on 24 cores and spend the run context-switching,
# so each arm gets a third of the box and the three together fill it exactly.
#
# ⛔ Splat a HASHTABLE, never an array. `@common` over a @('-Tag','px2a',...)
# array passes the elements POSITIONALLY, so '-Tag' landed in build_bo's first
# parameter ($Fill, an int) and all three arms died on a type conversion
# before the builder ever started.
#
# ⛔ THE VERIFY LINE IS NOT A BUILD GATE. spfy_vb_build writes the VIN BEFORE
# S4 JOIN, so a build that dies in S4 (SPFY_E_NOMEM prints only `join -4`)
# leaves a container with no `hash` chunk -- and spfy_vb_verify then reports
# "42 passed, 0 failed" on it. Three arms were read as successful that way.
# The real gate is the builder's exit code AND the "hash spliced into" line.
param([Parameter(Mandatory = $true)][string]$Tag,
      [int]$Threads = 8,
      [string]$F0 = "absent",
      [switch]$JoinF0)

$env:OMP_NUM_THREADS = "$Threads"
$out = "/home/wags/ctmp/crsmara_$Tag"
$p = @{
    Tag   = $Tag
    KBest = 16
    Flat  = '/home/wags/ctmp/donnast2_tg8_px2_flat_ob'
    Wav   = '/home/wags/ctmp/px2_audio'
    Drop  = '/home/wags/ctmp/drop_it2.txt'
    F0    = $F0
}
if ($JoinF0) { $p.JoinF0 = $true }
"arm $Tag  threads=$Threads  f0=$F0  joinf0=$($JoinF0.IsPresent)"

& '/home/wags/ctmp/vb_rvcrun/build_bo.ps1' @p
$rc = $LASTEXITCODE

$log = "$out/build.log"
$spliced = (Test-Path $log) -and (Select-String $log -Pattern 'hash spliced into' -Quiet)
$nof0 = if (Test-Path $log) {
    (Select-String $log -Pattern 'had no \.f0' | Select-Object -First 1).Line
} else { $null }

"---- GATE $Tag ----"
"build_bo rc     : $rc"
"hash spliced    : $spliced"
if ($nof0) { "⛔ MISSING F0    : $($nof0.Trim())" }
if (-not $spliced) {
    "⛔ S4 JOIN DID NOT COMPLETE -- this arm has no join-cost hash and is VOID."
    "   Check the tail of $log for ``join -4`` (SPFY_E_NOMEM)."
    exit 2
}
if ($nof0) {
    "⛔ Part of the corpus reached the builder with no pitch data -- VOID."
    exit 2
}
"✅ $Tag complete"
exit 0
