@echo off
rem Test van het tweede beeld (ca. 35 seconden, start en sluit vanzelf; gebruikt ook even het tweede scherm)
cd /d "%~dp0.."
start "" pyw -3.12 tests\tweedetest.py
