@echo off
rem ZoomTV DS - proef: madVR + LAV in een eigen venster
cd /d "%~dp0"
echo Onderdeel comtypes installeren (eenmalig)...
py -3.12 -m pip install --user --quiet --disable-pip-version-check comtypes > pip.log 2>&1
start "" pyw -3.12 dsproef.py
