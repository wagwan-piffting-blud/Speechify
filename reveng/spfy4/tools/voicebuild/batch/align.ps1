# Align ONLY the 460 new gap-batch recordings, then merge into a fresh flat dir.
#
# ⛔ PRETRAINED english_us_arpa, never the corpus-trained swi model. The swi
# model crushes vowels (aw 216.6 -> 30.7 ms) and doubles fricatives; the build
# still verified 42/0 and the ear caught it.
# ⚠ Wide beams retained: the defaults lost 48 of her 304 recordings.
# ⚠ MFA exits 127 unless the env's Library\bin is on PATH in the SAME call.
#
# The output dir is a NEW flat dir rather than an edit of the one the last
# build used, so the previous build stays exactly reproducible and the only
# variable between the two is the 460 added recordings.
# -Tag names this batch's dirs; -Old is the flat dir whose TextGrids are carried
# through untouched, so each round adds to the last instead of re-aligning it.
param([string]$Tag = "gap2",
      [string]$Mc  = "",
      [string]$Old = "/home/wags/ctmp/donnast2_tg8_arpacanon_flat_ob",
      [string]$Dict = "/home/wags/ctmp/arpa_canon.dict",
      [string]$Wav = "",
      [int]$Expect = 0)
$ErrorActionPreference = "Stop"
$MFA  = "/home/wags/.conda/envs/mfa"
$VB   = "/home/wags/Documents/Speechify/reveng/spfy4/tools/voicebuild"
$MC   = if ($Mc) { $Mc } else { "/home/wags/ctmp/${Tag}_mfa_corpus" }
$RAW  = "/home/wags/ctmp/donnast2_tg8_$Tag"
$FLAT = "/home/wags/ctmp/donnast2_tg8_${Tag}_flat"
$FIX  = "/home/wags/ctmp/donnast2_tg8_${Tag}_flat_ob_new"
$OLD  = $Old
$OUT  = "/home/wags/ctmp/donnast2_tg8_${Tag}_flat_ob"
$env:PATH = "$MFA/Library/bin;$MFA/Scripts;$MFA;" + $env:PATH

& "$MFA/bin/mfa" align `
    $MC $Dict english_us_arpa $RAW --clean -j 20 `
    --beam 100 --retry_beam 400 2>&1 | Select-Object -Last 15
Write-Output "ALIGN_RC=$LASTEXITCODE"

$tg = @(Get-ChildItem $RAW -Recurse -Filter *.TextGrid -ErrorAction SilentlyContinue)
Write-Output "TextGrids: $($tg.Count)"
if ($tg.Count -eq 0) { throw "no TextGrids produced" }

# --- flatten ---------------------------------------------------------------
New-Item -ItemType Directory -Force $FLAT | Out-Null
Get-ChildItem $FLAT -Filter *.TextGrid | Remove-Item -Force
foreach ($f in $tg) { Copy-Item $f.FullName -Destination $FLAT -Force }
Write-Output "flattened -> $FLAT  ($(@(Get-ChildItem $FLAT -Filter *.TextGrid).Count))"

# --- phrase-final obstruent repair -----------------------------------------
# MFA stops a fading phrase-final sibilant early and calls the tail silence;
# final /Z/ carries 35.6x the recording's silence floor PAST the boundary while
# the sonorant control reads 0.9x. Obstruents only -- repairing every final
# phone over-reached and regressed a build by ear.
# ⛔ --wav-dir is NOT optional. vb_finalfix defaults to the SHIPPED audio dir,
# and a batch staged anywhere else silently matches nothing: it reported
# "nothing extended" and exited 0 on 3,175 files it had skipped, so the repair
# never ran on the voice that shipped. It now exits 2 when most of a batch has
# no audio; that must stop the align, not scroll past.
if (-not $Wav) { throw "align.ps1 needs -Wav <audio dir> for vb_finalfix" }
& python "$VB/vb_finalfix.py" --tg $FLAT --out $FIX --classes obstruent --wav-dir $Wav
if ($LASTEXITCODE -ne 0) { throw "vb_finalfix failed with $LASTEXITCODE" }
Write-Output "repaired -> $FIX  ($(@(Get-ChildItem $FIX -Filter *.TextGrid).Count))"

# --- merge: old 1,348 untouched + the 460 new ------------------------------
if (Test-Path $OUT) { Remove-Item -Recurse -Force $OUT }
New-Item -ItemType Directory -Force $OUT | Out-Null
foreach ($f in [IO.Directory]::GetFiles($OLD, "*.TextGrid")) {
    Copy-Item $f -Destination $OUT
}
foreach ($f in [IO.Directory]::GetFiles($FIX, "*.TextGrid")) {
    Copy-Item $f -Destination $OUT -Force
}
$n = @([IO.Directory]::GetFiles($OUT, "*.TextGrid")).Count
Write-Output "`nmerged -> $OUT   $n TextGrids (expect $Expect)"
