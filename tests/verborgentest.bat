@echo off
rem Laat madVR los als het beeld verborgen is? (ca. 2 minuten, zonder geluid; sluit vanzelf)
cd /d "%~dp0.."
start "" pyw -3.12 tests\verborgentest.py
