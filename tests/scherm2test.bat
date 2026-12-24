@echo off
rem Test van de tweede ZoomTV op het andere scherm (ca. 50 seconden, start en sluit vanzelf)
cd /d "%~dp0.."
start "" pyw -3.12 tests\scherm2test.py
