# Avengers Beta uninstaller - removes the app, its shortcuts, its startup entry and its Settings > Apps entry.
param([switch]$Yes)
$ErrorActionPreference = "Continue"
$dest = Join-Path $env:LOCALAPPDATA "Programs\Avengers"
$exe  = Join-Path $dest "Avengers.exe"

Write-Host ""
Write-Host "  Uninstall Avengers from $dest" -ForegroundColor Cyan
$a = if ($Yes) { "yes" } else { Read-Host "  Remove Avengers and this PC's Avengers settings? (yes/no)" }
if ($a -notmatch '^(y|yes|haan|ha)$') { Write-Host "  Nothing removed."; exit 0 }

$running = Get-Process -Name "Avengers" -ErrorAction SilentlyContinue |
           Where-Object { $_.Path -and $_.Path.StartsWith($dest, [StringComparison]::OrdinalIgnoreCase) }
if ($running) { Write-Host "  Avengers is running - close it first, then uninstall again." -ForegroundColor Yellow; exit 1 }

# Startup entries: removed only when they start THIS install (a source-tree Avengers on the same PC is left alone).
$xml = (schtasks /Query /TN AvengersAssistant /XML 2>$null) -join "`n"
if ($xml -and $xml.IndexOf($dest, [StringComparison]::OrdinalIgnoreCase) -ge 0) { schtasks /Delete /TN AvengersAssistant /F | Out-Null }
$cmdFile = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Startup\Avengers.cmd"
if ((Test-Path $cmdFile) -and ((Get-Content $cmdFile -Raw).IndexOf($dest, [StringComparison]::OrdinalIgnoreCase) -ge 0)) { Remove-Item $cmdFile -Force }
Remove-Item -Recurse -Force (Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Avengers") -ErrorAction SilentlyContinue
$desk = Join-Path ([Environment]::GetFolderPath("Desktop")) "Avengers.lnk"
if (Test-Path $desk) {
    $t = (New-Object -ComObject WScript.Shell).CreateShortcut($desk).TargetPath
    if ($t -and $t.StartsWith($dest, [StringComparison]::OrdinalIgnoreCase)) { Remove-Item $desk -Force }
}
Remove-Item "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Avengers" -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item -Recurse -Force $dest -ErrorAction SilentlyContinue
if (Test-Path $dest) { Write-Host "  Some files were in use; delete $dest by hand." -ForegroundColor Yellow }
else { Write-Host "  Avengers removed." -ForegroundColor Green }
Start-Sleep -Seconds 2
