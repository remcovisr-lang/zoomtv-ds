@echo off
rem Test van live pauzeren en terugspoelen (ca. 1 minuut, start en sluit vanzelf)
cd /d "%~dp0.."
start "" pyw -3.12 tests\livetest.py
