@echo off
rem Meet of zoom, Superzoom en Ctrl+J kloppen (ca. 1,5 minuut, start en sluit vanzelf)
cd /d "%~dp0.."
start "" pyw -3.12 tests\zoomtest.py
