# ZoomTV DS: installatiebestand bouwen (installer\ZoomTV-DS-Setup-<versie>.exe) en daarna starten.
# Raakt ZoomTV zelf nooit aan. -NietStarten: alleen bouwen.
param([switch]$NietStarten)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$log = Join-Path $PSScriptRoot 'bouw.log'
try { Start-Transcript -Path $log -Force | Out-Null } catch { }
function Stoppen($t) {
    Write-Host $t -ForegroundColor Red
    Write-Host "Er is niets veranderd aan je pc. Zeg tegen Claude dat het bouwen mislukt is; hij leest bouw.log zelf."
    try { Stop-Transcript | Out-Null } catch { }
    exit 1
}
Write-Host "== Installatiebestand van ZoomTV DS bouwen ==" -ForegroundColor Cyan

. (Join-Path $PSScriptRoot 'kies_python.ps1')
if (-not $py) { Stoppen "Python niet gevonden." }

Write-Host "1/5  Onderdelen controleren..."
$ErrorActionPreference = 'Continue'      # waarschuwingen van pip mogen het script niet stoppen
& $py @pyArg -m pip install --quiet --disable-pip-version-check --no-warn-script-location pyinstaller "PySide6>=6.10,<6.12" "tzdata>=2024.1" comtypes
if ($LASTEXITCODE -ne 0) { Stoppen "Onderdelen installeren mislukt." }

Write-Host "2/5  Automatische tests..."
& $py @pyArg -m unittest discover -s tests -p "test_*.py"
if ($LASTEXITCODE -ne 0) { Stoppen "Een test is mislukt." }

Write-Host "3/5  Programma bouwen (duurt een paar minuten)..."
& $py @pyArg -m PyInstaller --noconfirm --clean --log-level WARN ZoomTV_DS.spec
if ($LASTEXITCODE -ne 0) { Stoppen "Bouwen mislukt." }

Write-Host "4/5  Controleren of het gebouwde programma start..."
$chk = Join-Path $env:TEMP 'zoomtvds_controle.txt'
Remove-Item $chk -ErrorAction SilentlyContinue
$env:ZOOMTVDS_BUILDCHECK = $chk
$p = Start-Process -FilePath 'dist\ZoomTV DS\ZoomTV DS.exe' -PassThru -Wait
Remove-Item Env:ZOOMTVDS_BUILDCHECK
if ($p.ExitCode -ne 0) {
    if (Test-Path $chk) { Get-Content $chk | Out-Host }
    Stoppen "ZoomTV DS.exe start niet (code $($p.ExitCode))."
}
Remove-Item $chk -ErrorAction SilentlyContinue
$p = Start-Process -FilePath 'dist\ZoomTV DS\ZoomTV DS speler.exe' -ArgumentList '--controle', "`"$chk`"" -PassThru -Wait -WindowStyle Hidden
if (Test-Path $chk) { Get-Content $chk | Out-Host }
if ($p.ExitCode -ne 0) { Stoppen "De speler start niet goed (code $($p.ExitCode))." }

Write-Host "5/5  Installatiebestand maken..."
$ver = (Select-String -Path 'config.py' -Pattern '^DS_VERSION = "([^"]+)"').Matches[0].Groups[1].Value
$iscc = @("${env:ProgramFiles(x86)}\Inno Setup 6", "$env:ProgramFiles\Inno Setup 6", "$env:LOCALAPPDATA\Programs\Inno Setup 6") |
    ForEach-Object { Join-Path $_ 'ISCC.exe' } | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { Stoppen "Inno Setup niet gevonden." }
& $iscc /Q "/DAppVer=$ver" zoomtv_ds.iss
$setup = Join-Path $PSScriptRoot "installer\ZoomTV-DS-Setup-$ver.exe"
if ($LASTEXITCODE -ne 0 -or -not (Test-Path $setup)) { Stoppen "Installatiebestand maken mislukt." }
Write-Host ""
Write-Host "KLAAR: $setup" -ForegroundColor Green
try { Stop-Transcript | Out-Null } catch { }
if (-not $NietStarten) { Start-Process $setup }
