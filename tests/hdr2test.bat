@echo off
rem HDR op beide schermen tegelijk (ca. 80 seconden, zonder geluid; sluit vanzelf)
cd /d "%~dp0.."
start "" pyw -3.12 tests\hdr2test.py
