# Leest alleen: wat heeft Windows zelf genoteerd over het stoppen of vastlopen van ZoomTV? Resultaat: foutencheck.log
$uit = Join-Path (Split-Path $PSScriptRoot) "foutencheck.log"
$r = Get-WinEvent -FilterHashtable @{LogName='Application'; Id=1000,1001,1002; StartTime=(Get-Date).AddHours(-6)} -ErrorAction SilentlyContinue |
  Where-Object { $_.Message -match 'ZoomTV|madVR|LAV' } | Sort-Object TimeCreated |
  ForEach-Object { "$($_.TimeCreated.ToString('HH:mm:ss')) [$($_.Id)] " + ($_.Message -replace '\s+',' ') }
if (-not $r) { $r = "niets gevonden" }
@("Gemaakt $(Get-Date -Format 'HH:mm:ss')") + $r | Out-File -Encoding utf8 $uit
