@echo off
rem Test: blijft het beeld haperen nadat de provider even stilviel? (ca. 45 seconden, sluit vanzelf)
cd /d "%~dp0.."
start "" pyw -3.12 tests\hapertest.py
