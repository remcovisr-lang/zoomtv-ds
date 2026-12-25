@echo off
rem Loopt het geluid gelijk met het beeld? (ca. 35 seconden, heel zachte piepjes; sluit vanzelf)
cd /d "%~dp0.."
start "" pyw -3.12 tests\geluidtest.py kort
