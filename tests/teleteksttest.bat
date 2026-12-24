@echo off
rem Test van tv-ondertitels en teletekst (ca. 30 seconden, start en sluit vanzelf)
cd /d "%~dp0.."
start "" pyw -3.12 tests\ttxtest.py
