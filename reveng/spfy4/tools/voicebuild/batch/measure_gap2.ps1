# Measure the gap-batch arm against the baseline it replaces.
#
# ⛔ Both arms go through IDENTICAL processing and both are named by their vin
# hash before any number is read. Baseline E2FFFB00087F12BF = crsmara_bg.
#
#   accent   "the NAtional weather service", +7.7 st on the baseline. A
#            tripwire the user judges by ear, not an automatic reject.
#   seams    total st/s only. The median moves on noise and an arm that makes
#            MORE seams can improve it while sounding worse.
param([string]$New = "/home/wags/ctmp/crsmara_gap2",
      [string]$Base = "/home/wags/ctmp/crsmara_bg")
$ErrorActionPreference = "Stop"
$VB = "/home/wags/Documents/Speechify/reveng/spfy4/tools/voicebuild"
$EX = "/home/wags/Documents/Speechify/examples"

foreach ($v in $Base, $New) {
    Write-Output ("{0,-24} vin md5 {1}" -f (Split-Path $v -Leaf),
                  (Get-FileHash "$v/crsmara.vin" -Algorithm MD5).Hash.Substring(0, 16))
}

$nws = (Get-Content "$EX/nws_warning.txt" -Raw).Trim()
Write-Output "`n=== ACCENT (semitones relative to each arm's own median) ==="
Push-Location $VB
& python vb_pitchcmp.py --voice $Base --voice $New `
    --words national,weather,service --text $nws

Write-Output "`n=== SEAMS (read total st/s) ==="
& python vb_seamf0.py --voice $Base --voice $New --voice jill `
    --textfile "$EX/nws_warning.txt" --textfile "$EX/wisconsin_cdw.txt"
Pop-Location
