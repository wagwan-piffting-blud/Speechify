# Plain renders of examples\*.txt for each arm -- no A/B, no pairing.
#
# He asked for isolation rather than comparison: "can we do a couple plain
# renders of the examples/*.txt files? I would like to hear it in isolation."
# So each file is one wav per arm, named <example>__<arm>.wav so they sort
# together per text and the arms sit side by side in a directory listing.
param([string[]]$Arms = @('px2jd','px2bd','px2ad','st2Cd','pxAd'),
      [string]$Out = '/home/wags/ctmp/px2_plain')

$SYN = '/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth'
$EX  = '/home/wags/Documents/Speechify/examples'
New-Item -ItemType Directory -Force $Out | Out-Null

foreach ($t in $Arms) {
    $d = "/home/wags/ctmp/crsmara_$t"
    $vin = "$d/crsmara.vin"; $vdb = "$d/crsmara8.vdb"; $vcf = "$d/crsmara.vcf"
    # ⚠ ${t} not $t -- PowerShell reads "$t:" as a drive-qualified variable
    # reference and fails to parse the string outright.
    if (-not (Test-Path $vin)) { "⛔ ${t}: no vin"; continue }
    # ⚠ Some arm dirs carry the vcf as a hardlink from the source arm; a
    # missing one silently changes selection weights, so it is checked here
    # rather than letting spfy_synth fall back.
    if (-not (Test-Path $vcf)) { "⛔ ${t}: no vcf"; continue }
    foreach ($f in (Get-ChildItem "$EX/*.txt")) {
        $o = Join-Path $Out ("{0}__{1}.wav" -f $f.BaseName, $t)
        & $SYN $vin $vdb $vcf --file $f.FullName $o *> $null
        if (Test-Path $o) {
            $kb = [math]::Round((Get-Item $o).Length/1KB)
            # 8 kHz 16-bit mono => ~15.6 KB per second of audio
            "{0,-34} {1,7} KB  {2,5:N1} s" -f (Split-Path $o -Leaf), $kb, ($kb/15.6)
        } else { "⛔ ${t} / $($f.BaseName): no output" }
    }
}
"`n-> $Out"
