# Run a command and report its PEAK private memory, to tell an address-space
# wall apart from a logic error. A 32-bit process without LARGE_ADDRESS_AWARE
# dies near 2,048 MB private; a logic error dies wherever it likes.
param([Parameter(Mandatory = $true)][string]$Exe,
      [string[]]$CmdArgs = @(),
      [string]$Log = "/home/wags/ctmp/qwen/memwatch.log")

$psi = New-Object Diagnostics.ProcessStartInfo
$psi.FileName = $Exe
foreach ($x in $CmdArgs) { $psi.ArgumentList.Add($x) }
$psi.RedirectStandardOutput = $true
$psi.RedirectStandardError = $true
$psi.UseShellExecute = $false

$p = [Diagnostics.Process]::Start($psi)
$out = $p.StandardOutput.ReadToEndAsync()
$err = $p.StandardError.ReadToEndAsync()

$peakPriv = 0L
$peakWs = 0L
while (-not $p.HasExited) {
    try {
        $p.Refresh()
        if ($p.PrivateMemorySize64 -gt $peakPriv) { $peakPriv = $p.PrivateMemorySize64 }
        if ($p.WorkingSet64 -gt $peakWs) { $peakWs = $p.WorkingSet64 }
    } catch { }
    Start-Sleep -Milliseconds 150
}
$p.WaitForExit()

($out.Result + "`n--- stderr ---`n" + $err.Result) | Set-Content $Log
"exit        : $($p.ExitCode)"
"peak private: {0:N0} MB" -f ($peakPriv / 1MB)
"peak workset: {0:N0} MB" -f ($peakWs / 1MB)
"log         : $Log"
if (($peakPriv / 1MB) -gt 1800) {
    "==> at the 2 GB 32-bit address-space wall"
}
