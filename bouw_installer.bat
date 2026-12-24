@echo off
rem Installatiebestand van ZoomTV DS bouwen en daarna starten (ZoomTV zelf blijft zoals het is)
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0bouw_installer.ps1"
if errorlevel 1 pause
