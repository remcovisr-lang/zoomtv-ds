@echo off
rem Test van het geluid (ca. 60 seconden, met zachte piepjes; sluit vanzelf)
cd /d "%~dp0.."
start "" pyw -3.12 tests\geluidtest.py
