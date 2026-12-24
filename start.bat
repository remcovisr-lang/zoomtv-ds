@echo off
rem ZoomTV DS starten (DirectShow: madVR + LAV uit het K-Lite Codec Pack)
cd /d "%~dp0"
py -3.12 -c "import comtypes" >nul 2>nul || py -3.12 -m pip install --user --quiet --disable-pip-version-check comtypes
start "" pyw -3.12 zoomtv_ds.py
