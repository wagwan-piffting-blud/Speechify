<#
.SYNOPSIS
  Build a voice end to end, in the order that actually works.

.DESCRIPTION
  The step ORDER is not cosmetic and is the reason this exists. The join
  whitelist must be applied LAST, after `mean` and `durt`:

    build -> VERIFY ADDRESSING -> bootstrap hash -> mean -> durt
          -> harvest pools -> POOL HASH

  Running `vb_mean_apply` / `vb_trees_apply` on top of an already-applied
  68 MB pool hash produced a voice whose ASR word error was 56.4% where the
  correct order gave 18.9%, with every intermediate check (ctx cross-check,
  unit count, join miss rate) looking identical. Nothing downstream reports
  it, so the order is enforced here rather than remembered.

  ⭐ STEP 2 EXISTS BECAUSE NOTHING ELSE CATCHES A MIS-ADDRESSED UNIT.
  `local_pos` is a u16, and the inventory builder used to clamp it, so every
  unit past 65,535 ms into a recording addressed the SAME audio -- 74,764 of
  Donna's 345,422 units (21.64%), each playing whatever sits at 65.535 s
  wherever it was chosen. That is the stutter, and it survived every check in
  this script: unit count, ctx cross-check, join miss rate, ASR word error and
  the F0 gate all looked normal while a fifth of the inventory was aliased.
  Jill never showed it because her longest render is 8.7 s. The check is cheap
  and runs BEFORE the five steps that depend on the inventory.

  Two more traps this encodes:

    * mingw must be on PATH in the SAME shell that runs the C tools, or they
      build/run but produce nothing.
    * The pools file is keyed by UNIT ID. Re-harvest it after ANY rebuild --
      a pools file from a previous build silently describes units that no
      longer exist.

.PARAMETER Voice
  donnart | jillrt

.PARAMETER TrimSilence
  Shrink non-pau spans to their voiced extent. MEASURED HARMFUL on donnart
  (WER 18.9% -> 50.0%); dropping such units was worse still (59.2%). Off by
  default; kept so the experiment is repeatable, not because it is advised.

.EXAMPLE
  .\build_voice.ps1 -Voice donnart
  .\build_voice.ps1 -Voice donnart -SkipBuild -Measure
#>
param(
    # ⭐ NO ValidateSet. It listed every arm ever built and had to be edited in
    # lockstep with the `-in @(...)` below and with vb_listen.VOICES; updating
    # only some of the three is a bug that has already shipped twice. The voice
    # is validated against the FILESYSTEM further down instead, which cannot
    # go stale.
    [string]$Voice = 'donnart',
    # Build a variant into its OWN folder from another voice's corpus, so the
    # good build is never overwritten while a candidate is being judged.
    [string]$AudioFrom = '',
    # Point at an alternate corpus -- e.g. vb_recrop's repaired audio. The
    # ORIGINAL dirs are never written, so the two builds stay comparable and
    # both remain renderable for an A/B listen.
    #
    # ⚠ NOT $WavDir/$TgDir. PowerShell variable names are CASE-INSENSITIVE, so
    # a parameter called $WavDir is the same variable as the local $wavDir this
    # script already uses -- `$wavDir = Join-Path $out 'audio'` silently
    # overwrote the argument and the override line became a self-assignment.
    # The build then ran on the ORIGINAL corpus while printing no complaint.
    [string]$CorpusWav = '',
    [string]$CorpusTg = '',
    # JSON with an `exclude` list of stems for vb_build1 to leave out.
    [string]$Drop = '',
    # Reference voice for the per-phone duration floor (e.g. jill); empty = off.
    [string]$DurFloor = '',
    [double]$DurFloorPct = 2.0,
    # 100 = no ceiling (the old behaviour). 99 withholds units LONGER than the
    # reference voice's p99 for that phone.
    [double]$DurCeilPct = 100.0,
    # Normalise every recording's speech level to this dBFS before the u-law
    # encode. 0 = off. jill sits at -13.4, tom -11.4, ours -16.9.
    [double]$LevelTarget = 0.0,
    # Reference dictionary; units from words absent from it are withheld
    # because the FE invented their pronunciation. '' = off.
    [string]$DropL2S = '',
    # Explicit word exclusions, for mispronunciations no dictionary can see.
    [string]$DropWords = '',
    [ValidateSet('prefer-real', 'equal')][string]$RvcPolicy = 'prefer-real',
    # Comma list of phones converted units may serve. Empty = the old
    # behaviour, which admitted them for every phone and measured worse than
    # admitting none at all.
    [string]$RvcPhones = '',
    # Comma list of phones where converted units are NOT stripped by
    # prefer-real. Her own audio still wins for every other phone.
    [string]$RvcEqualPhones = '',
    [switch]$TrimSilence,
    [switch]$SkipBuild,
    [switch]$Measure,
    [int]$PoolLines = 1200,
    [string]$Mingw = 'C:/msys64/mingw64/bin'
)

$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $here

# ⚠ TWO OPPOSING REQUIREMENTS, AND BOTH BITE.
#   * The C tools need mingw on PATH in the SAME shell, or they start and
#     silently produce nothing.
#   * Prepending mingw SHADOWS the Python interpreter -- mingw ships its own,
#     without numpy, so every Python step dies with ModuleNotFoundError.
# Resolve the real interpreter FIRST and invoke it explicitly thereafter.
# ⚠ Explicitly skip any mingw python. Running this script twice in one session
# otherwise picks up the PATH the FIRST run prepended, and every Python step
# dies on ModuleNotFoundError with a misleading "measure step failed".
$py = (Get-Command python -All -ErrorAction Stop |
       Where-Object { $_.Source -notlike '*msys*' -and
                      $_.Source -notlike '*mingw*' } |
       Select-Object -First 1).Source
if (-not $py) { throw "no non-mingw python on PATH" }
Write-Host "python: $py"
$savedPath = $env:PATH
if (Test-Path $Mingw) { $env:PATH = "$Mingw;$env:PATH" }

$repo = (Resolve-Path (Join-Path $here '../../../..')).Path
$vdir = Join-Path $repo "reveng/en-US/$Voice"
$out = Join-Path $vdir 'output'
$vin = Join-Path $vdir "$Voice.vin"
$vdb = Join-Path $vdir "${Voice}8.vdb"
$keys = Join-Path $vdir "$Voice.keys"
$pairs = "/home/wags/ctmp/${Voice}_pairs.bin"
$chunk = "/home/wags/ctmp/${Voice}_hash.chunk"
$pools = "/home/wags/ctmp/${Voice}_pools.bin"

$srcVoice = if ($AudioFrom) { $AudioFrom } else { $Voice }
$srcOut = Join-Path (Join-Path $repo "reveng/en-US/$srcVoice") 'output'
# The target voice's own folder may not exist yet -- a new arm is created
# below. The CORPUS has to exist, and naming one that does not is the mistake
# the ValidateSet used to catch, so catch it here and say what is available.
if (-not (Test-Path $srcOut)) {
    $avail = Get-ChildItem (Join-Path $repo 'reveng/en-US') -Directory |
             Where-Object { (Test-Path (Join-Path $_.FullName 'output/audio')) -or
                            (Test-Path (Join-Path $_.FullName 'output/render')) } |
             ForEach-Object { $_.Name }
    throw ("no corpus for '$srcVoice' at $srcOut`n" +
           "voices that have one: " + ($avail -join ', ') + "`n" +
           "(pass -AudioFrom <voice> to build a new arm from another's corpus)")
}
# ⭐ THE BRANCH IS A PROPERTY OF THE CORPUS, NOT OF THE NAME. A voice built
# from RECORDINGS has `output/audio`; one built from our own RENDERS has
# `output/render`. Asking the filesystem cannot go stale, where the name list
# it replaces sent donnawd's build to a `render/` directory that did not exist
# because the name had been added to the ValidateSet and not to this line.
if (Test-Path (Join-Path $srcOut 'audio')) {
    $out = $srcOut          # corpus comes from the source voice
    $wavDir = Join-Path $out 'audio'
    $tgDir = Join-Path $out 'audio_tg'
    # RVC-ingested recordings carry ENGINE segmentation (rvc_seg) and no
    # TextGrid; her own 302 have TextGrids and no .seg. vb_build1 prefers a
    # .seg per file, so passing this gives the converted material exact
    # boundaries while hers are untouched.
    $rvcSeg = Join-Path $out 'rvc_seg'
    $segArgs = if (Test-Path $rvcSeg) { @('--seg-dir', $rvcSeg) } else { @() }
} else {
    $wavDir = Join-Path $out 'render'
    $tgDir = Join-Path $out 'render_tg'
    # jillrt has engine-exact boundaries; use them instead of the aligner.
    $segArgs = @('--seg-dir', (Join-Path $out 'render_seg'))
}

# Explicit dirs win, so a repaired corpus can be built without disturbing the
# one the current voice was built from.
if ($CorpusWav) { $wavDir = $CorpusWav }
if ($CorpusTg) { $tgDir = $CorpusTg }
if (-not (Test-Path $wavDir)) { throw "no such wav dir: $wavDir" }
if (-not (Test-Path $tgDir)) { throw "no such TextGrid dir: $tgDir" }
Write-Host "corpus: $wavDir"
Write-Host "  tg:   $tgDir"
if ($Drop) {
    if (-not (Test-Path $Drop)) { throw "no such drop list: $Drop" }
    Write-Host "  drop: $Drop"
}
# A variant builds into its OWN folder; create it rather than failing at write.
if (-not (Test-Path $vdir)) { New-Item -ItemType Directory $vdir | Out-Null }

function Step([string]$name, [scriptblock]$body) {
    Write-Host ""
    Write-Host "=== $name " -NoNewline
    Write-Host ('=' * [Math]::Max(0, 60 - $name.Length))
    $t = Get-Date
    & $body
    if ($LASTEXITCODE -ne 0 -and $null -ne $LASTEXITCODE) {
        throw "$name failed (exit $LASTEXITCODE)"
    }
    Write-Host ("  [{0:n1}s]" -f ((Get-Date) - $t).TotalSeconds)
}

if (-not $SkipBuild) {
    Step '1/7 build inventory' {
        $bargs = @('vb_build1.py', '--wav-dir', $wavDir, '--tg-dir', $tgDir,
                   '--voice', $Voice, '--out-dir', $vdir,
                   '--rvc-policy', $RvcPolicy) + $segArgs
        if ($Drop) { $bargs += @('--drop', $Drop) }
        if ($RvcPhones) { $bargs += @('--rvc-phones', $RvcPhones) }
        if ($RvcEqualPhones) {
            $bargs += @('--rvc-equal-phones', $RvcEqualPhones)
        }
        if ($DurFloor) {
            $bargs += @('--dur-floor', $DurFloor,
                        '--dur-floor-pct', "$DurFloorPct",
                        '--dur-ceil-pct', "$DurCeilPct")
        }
        if ($DropL2S) { $bargs += @('--drop-l2s', $DropL2S) }
        if ($DropWords) { $bargs += @('--drop-words', $DropWords) }
        if ($LevelTarget -ne 0.0) {
            $bargs += @('--level-target', "$LevelTarget")
        }
        if ($TrimSilence) { $bargs += '--trim-silence' }
        & $py @bargs
    }

    # ⭐ GATE. vb_build1 refuses internally on an overflow, but this reads the
    # WRITTEN VIN and VDB back and checks the addressing the engine will
    # actually perform -- a different code path, so it can catch a writer that
    # is wrong rather than a builder that knows it is. Non-zero exit stops the
    # run here instead of after five steps and a measurement pass.
    Step '2/7 verify unit addressing (local_pos)' {
        & $py vb_lpclamp.py --voices $Voice
    }

    # Bootstrap: the voice must be able to RENDER before its own preselection
    # pools can be harvested, so a cheap triphone whitelist goes on first and
    # is replaced at step 7.
    Step '3/7 bootstrap join costs (triphone)' {
        ./vb_hash_cost $vin $vdb $keys $pairs
        ./vb_hash_pack --pairs $pairs $chunk
        & $py vb_hash_apply.py $vin $chunk
    }

    Step '4/7 mean chunk' {
        & $py vb_mean_apply.py $vin --render-dir $wavDir
    }

    Step '5/7 durt leaves' {
        & $py vb_trees_apply.py $vin
    }

    Step '6/7 harvest preselection pools' {
        # ⚠ AFTER the rebuild, always. Pools are keyed by unit id.
        & $py vb_poolcap.py $Voice --n $PoolLines --build-set --out $pools
    }

    # ⚠ LAST. mean/durt must not run after this.
    Step '7/7 pool-derived join whitelist' {
        ./vb_hash_cost $vin $vdb $keys $pairs $pools
        ./vb_hash_pack --pairs $pairs $chunk
        & $py vb_hash_apply.py $vin $chunk
    }
}

if ($Measure) {
    $ref = if ($Voice -eq 'donnart') { 'jill' } else { 'jill' }
    # ⚠ ADDRESSING FIRST, and it aborts the pass. Every number below describes
    # the inventory the engine actually reaches; if a fifth of it is aliased,
    # they are all measurements of the wrong thing and they will still look
    # reasonable. Ask the question that invalidates the rest before spending
    # the time.
    Step 'verify: unit addressing (local_pos)' {
        & $py vb_lpclamp.py --voices "$ref,$Voice"
    }
    Step 'verify: unit tiling' {
        & $py vb_contig.py --voices "$ref,$Voice"
    }
    Step 'measure: join misses' {
        & $py vb_joins.py --n 30 --voices "$ref,$Voice"
    }
    Step 'measure: dropout rate' {
        & $py vb_gaprate.py --n 24 --voices "$ref,$Voice"
    }
    Step 'measure: ASR word error' {
        $d = "/home/wags/ctmp/vb_asrcheck_$Voice"
        if (Test-Path $d) { Remove-Item -Recurse -Force $d }
        & $py vb_asrcheck.py --n 12 --voices "$ref,$Voice" --dir $d
    }
    if ($Voice -eq 'donnart') {
        Step 'measure: F0 gate vs her own recordings' {
            & $py vb_donna_gate.py --n 60
        }
    }
}

$env:PATH = $savedPath      # leave the caller's session as we found it
Write-Host ""
Write-Host "done: $vin"
