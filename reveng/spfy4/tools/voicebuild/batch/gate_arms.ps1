# durtexpand + every gate, for each px2 arm, in one pass.
#
# ⛔ Gate the ARM, not the build directory. `spfy_vb_build` writes the VIN
# BEFORE S4 JOIN, so an arm whose S4 died still has a VIN that verifies 42/0
# with no `hash` chunk. Each arm is checked for the "hash spliced into" line
# before any number is read off it.
#
# The four gates, and what each is for:
#   edgef0    per-key edge-F0 spread + % of requests landing in a flat context
#             -- the defect this whole corpus exists to fix (ours 2.58, jill 5.57)
#   seamf0    >2 st/s, the ONE cue blind listening actually detected
#   pitchcmp  the "NAtional" accent tripwire -- reported, never auto-rejecting
#   verify    container integrity, 42/0
param([string[]]$Arms = @('px2a','px2j','px2b'),
      [switch]$SkipExpand)

$VB   = '/home/wags/Documents/Speechify/reveng/spfy4/tools/voicebuild'
$PYV  = '/home/wags/.venvs/speechify/bin/python'
$V    = '/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_vb_verify'
$EX   = '/home/wags/Documents/Speechify/examples'
$NWS  = "$EX/nws_warning.txt"
$WIS  = "$EX/wisconsin_cdw.txt"

Push-Location $VB
foreach ($t in $Arms) {
    $src = "/home/wags/ctmp/crsmara_$t"
    $dst = "/home/wags/ctmp/crsmara_${t}d"
    "`n================ $t ================"

    if (-not (Test-Path "$src/crsmara.vin")) { "⛔ $src has no vin -- skipped"; continue }
    $log = "$src/build.log"
    if (-not ((Test-Path $log) -and (Select-String $log -Pattern 'hash spliced into' -Quiet))) {
        "⛔ S4 JOIN never spliced -- VOID, not gating it"
        continue
    }
    $vinMB = [math]::Round((Get-Item "$src/crsmara.vin").Length/1MB,1)
    $md5   = (Get-FileHash "$src/crsmara.vin" -Algorithm MD5).Hash.Substring(0,16)
    "vin $vinMB MB  md5 $md5"

    if (-not $SkipExpand) {
        "-- durtexpand --match slope"
        & $PYV "$VB/vb_durtexpand.py" --voice $src --match slope `
            --name crsmara --out $dst 2>&1 | Select-Object -Last 8
    }
    if (-not (Test-Path "$dst/crsmara.vin")) { "⛔ durtexpand produced no vin"; continue }

    "-- verify"
    & $V --vin "$dst/crsmara.vin" --vdb "$dst/crsmara8.vdb" --expect-clean `
        *> "$dst/verify.log"
    (Select-String "$dst/verify.log" -Pattern 'passed' | Select-Object -Last 1).Line

    "-- edgef0 (per-key spread, % flat)   ours 2.58 -> ? , jill 5.57"
    & $PYV "$VB/vb_edgef0.py" --voice $dst --ref jill --top 3000 2>&1 |
        Select-Object -Last 12

    "-- seamf0 (>2 st/s)   baseline 1.286, pxAd 1.071, jill 0.331"
    & $PYV "$VB/vb_seamf0.py" --voice $dst --voice jill `
        --textfile $NWS --textfile $WIS 2>&1 | Select-Object -Last 14

    "-- pitchcmp (accent tripwire, NOT an auto-reject)   baseline +7.72"
    & $PYV "$VB/vb_pitchcmp.py" --voice $dst --words national --text $NWS 2>&1 |
        Select-Object -Last 8
}
Pop-Location
"`ndone $(Get-Date -Format 'HH:mm:ss')"
