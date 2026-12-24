@echo off
rem Test of ondertitels werken (ca. 25 seconden, start en sluit vanzelf)
cd /d "%~dp0.."
start "" pyw -3.12 tests\subtest.py
