@echo off
cd /d "%~dp0"
python -m extrator.deduplicar_anexos %*
if errorlevel 1 pause
