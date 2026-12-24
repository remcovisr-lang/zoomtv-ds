@echo off
rem Installatiebestand van ZoomTV DS bouwen (ZoomTV zelf blijft zoals het is); ZoomTV DS werkt zichzelf daarna bij
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0bouw_installer.ps1" -NietStarten
if errorlevel 1 pause
