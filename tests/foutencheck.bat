@echo off
rem Leest in het Windows-logboek wat er over ZoomTV staat (paar seconden, verandert niets)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0foutencheck.ps1"
