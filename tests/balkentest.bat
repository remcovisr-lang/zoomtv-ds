@echo off
rem Test van zwarte balken weghalen, HDR vooraf herkennen en Superzoom schuiven (ca. 2,5 minuut, start en sluit vanzelf)
cd /d "%~dp0.."
start "" pyw -3.12 tests\opnametest.py balken schuif
