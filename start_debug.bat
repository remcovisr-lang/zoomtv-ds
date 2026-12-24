@echo off
rem ZoomTV DS met een zichtbaar venster voor foutmeldingen
cd /d "%~dp0"
py -3.12 -c "import comtypes" >nul 2>nul || py -3.12 -m pip install --user --quiet --disable-pip-version-check comtypes
py -3.12 zoomtv_ds.py
pause
