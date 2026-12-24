@echo off
rem madVR-gegevens in beeld aan/uit: sluit eerst ZoomTV DS, druk in het venster op Ctrl+J en sluit het daarna
cd /d "%~dp0proef"
start "" pyw -3.12 dsproef.py madvrinfo
