@echo off
rem Test van HDR en Superzoom schuiven, daarna de gewone zoommeting (ca. 2,5 minuut, start en sluit vanzelf)
cd /d "%~dp0.."
start "" pyw -3.12 tests\opnametest.py hdr schuif zoom
