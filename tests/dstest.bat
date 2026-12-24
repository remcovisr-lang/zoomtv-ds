@echo off
rem Zelftest van ZoomTV DS (duurt een paar minuten, sluit vanzelf)
cd /d "%~dp0.."
start "" pyw -3.12 tests\dstest.py %*
