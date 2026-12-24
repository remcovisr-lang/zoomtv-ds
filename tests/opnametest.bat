@echo off
rem Test van opnemen en zwarte balken weghalen (ca. 2 minuten, start en sluit vanzelf)
cd /d "%~dp0.."
start "" pyw -3.12 tests\opnametest.py
