# Gedeelde Python-keuze voor install.bat, bouw_exe.bat en start.bat: overal DEZELFDE Python.
# Voorkeur 3.12, dan 3.13 (best getest met PySide6 en PyInstaller), anders de nieuwste.
# De keuze wordt bewaard in python_keuze.txt; start.bat leest die ook.
$py = $null; $pyArg = @()
$oldEapKies = $ErrorActionPreference
$ErrorActionPreference = 'Continue'          # een ontbrekende versie mag het script nooit laten stoppen
if (Get-Command py -ErrorAction SilentlyContinue) {
    foreach ($v in @('3.12', '3.13', '3')) {
        & py "-$v" -c "import sys" 2>$null
        if ($LASTEXITCODE -eq 0) { $py = 'py'; $pyArg = @("-$v"); break }
    }
}
if (-not $py -and (Get-Command python -ErrorAction SilentlyContinue)) { $py = 'python'; $pyArg = @() }
if ($py) {
    $pyVer = & $py @pyArg -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
    Write-Host "Python: $py $pyArg  (versie $pyVer)"
    # voor start.bat: alleen de versie-keuze voor de py-starter (bv. -3.12), of leeg bij 'python'
    Set-Content -Path (Join-Path $PSScriptRoot 'python_keuze.txt') -Value ("$pyArg".Trim()) -Encoding ASCII
}
$ErrorActionPreference = $oldEapKies
