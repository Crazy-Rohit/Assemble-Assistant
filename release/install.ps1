# Avengers Beta installer - per user, no admin rights.
# Copies the app to %LOCALAPPDATA%\Programs\Avengers, adds Start Menu / Desktop shortcuts and an entry in
# Settings > Apps (so it can be uninstalled normally). An update keeps this PC's settings (memory\) and logs.
param([switch]$NoDesktop, [switch]$NoSetup)
$ErrorActionPreference = "Stop"
$src  = $PSScriptRoot
$dest = Join-Path $env:LOCALAPPDATA "Programs\Avengers"
$ver  = (Get-Content (Join-Path $src "VERSION.txt") -ErrorAction SilentlyContinue | Select-Object -First 1)
if (-not $ver) { $ver = "beta" }

Write-Host ""
Write-Host "  AVENGERS $ver - installer" -ForegroundColor Cyan
Write-Host "  Installing to: $dest"
Write-Host ""

$running = Get-Process -Name "Avengers" -ErrorAction SilentlyContinue |
           Where-Object { $_.Path -and $_.Path.StartsWith($dest, [StringComparison]::OrdinalIgnoreCase) }
if ($running) {
    Write-Host "  Avengers is running. Close it (type 'exit' in its window), then run this installer again." -ForegroundColor Yellow
    exit 1
}

$free = (Get-PSDrive -Name ($env:LOCALAPPDATA.Substring(0,1))).Free
if ($free -lt 1.5GB) { Write-Host "  Need about 1.5 GB free disk space." -ForegroundColor Red; exit 1 }

New-Item -ItemType Directory -Force -Path $dest | Out-Null
# Copy everything except this PC's own data folders (kept on update).
robocopy "$src" "$dest" /E /XD "memory" "logs" /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { Write-Host "  Copy failed (robocopy code $LASTEXITCODE)." -ForegroundColor Red; exit 1 }
New-Item -ItemType Directory -Force -Path (Join-Path $dest "memory") | Out-Null
# Downloaded files carry a 'from the internet' mark; this app's own files don't need it.
Get-ChildItem -Path $dest -Recurse -File | Unblock-File -ErrorAction SilentlyContinue

$exe = Join-Path $dest "Avengers.exe"
$ico = $exe
$shell = New-Object -ComObject WScript.Shell
function New-Link([string]$path, [string]$arguments, [string]$desc) {
    $l = $shell.CreateShortcut($path)
    $l.TargetPath = $exe; $l.Arguments = $arguments; $l.WorkingDirectory = $dest
    $l.IconLocation = "$ico,0"; $l.Description = $desc
    $l.Save()
}
$menu = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Avengers"
New-Item -ItemType Directory -Force -Path $menu | Out-Null
New-Link (Join-Path $menu "Avengers.lnk") "--hud --voice --live" "Avengers - voice assistant (real actions)"
New-Link (Join-Path $menu "Avengers (practice - nothing really happens).lnk") "--hud --voice" "Avengers in dry-run mode"
New-Link (Join-Path $menu "Avengers setup again.lnk") "onboard --reset" "Run the 6-question setup again"
$ul = $shell.CreateShortcut((Join-Path $menu "Uninstall Avengers.lnk"))
$ul.TargetPath = "powershell.exe"
$ul.Arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$dest\uninstall.ps1`""
$ul.WorkingDirectory = $env:TEMP; $ul.IconLocation = "$ico,0"; $ul.Save()
if (-not $NoDesktop) {
    New-Link (Join-Path ([Environment]::GetFolderPath("Desktop")) "Avengers.lnk") "--hud --voice --live" "Avengers"
}

# Settings > Apps entry (per user: HKCU, no admin).
$key = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Avengers"
New-Item -Path $key -Force | Out-Null
$kb = [int]((Get-ChildItem $dest -Recurse -File | Measure-Object Length -Sum).Sum / 1KB)
Set-ItemProperty $key -Name DisplayName -Value "Avengers (Beta)"
Set-ItemProperty $key -Name DisplayVersion -Value $ver
Set-ItemProperty $key -Name Publisher -Value "Avengers"
Set-ItemProperty $key -Name DisplayIcon -Value $exe
Set-ItemProperty $key -Name InstallLocation -Value $dest
Set-ItemProperty $key -Name EstimatedSize -Value $kb -Type DWord
Set-ItemProperty $key -Name NoModify -Value 1 -Type DWord
Set-ItemProperty $key -Name NoRepair -Value 1 -Type DWord
Set-ItemProperty $key -Name UninstallString -Value "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$dest\uninstall.ps1`""

Write-Host "  Installed." -ForegroundColor Green
Write-Host "  Start it from the Start Menu or Desktop: 'Avengers'.  Push-to-talk: Ctrl+Shift+A"
Write-Host ""

if (-not $NoSetup -and -not (Test-Path (Join-Path $dest "memory\config.json"))) {
    Write-Host "  First start on this PC: a short setup (6 questions) opens now." -ForegroundColor Cyan
    Start-Process -FilePath $exe -ArgumentList "onboard" -WorkingDirectory $dest -Wait
}
