@echo off
rem Test van zwarte balken weghalen en HDR vooraf herkennen (ca. 1,5 minuut, start en sluit vanzelf)
cd /d "%~dp0.."
start "" pyw -3.12 tests\opnametest.py balken
