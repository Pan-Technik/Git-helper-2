@echo off
rem Copilot -> Azure DevOps: ado.cmd kontekst / ado.cmd apply
rem Uzywa Pythona wbudowanego w Azure CLI, wiec osobny Python nie jest potrzebny.
setlocal
cd /d "%~dp0"
set "PYEXE="
set "AZCMD="
for /f "delims=" %%A in ('where az.cmd 2^>nul') do if not defined AZCMD set "AZCMD=%%A"
if defined AZCMD for %%B in ("%AZCMD%") do if exist "%%~dpB..\python.exe" set "PYEXE=%%~dpB..\python.exe"
if not defined PYEXE (
  where python >nul 2>nul && set "PYEXE=python"
)
if not defined PYEXE (
  echo Nie znalazlam Azure CLI ani Pythona. Zainstaluj Azure CLI i sprobuj ponownie.
  pause
  exit /b 1
)
"%PYEXE%" ado.py %*
if errorlevel 1 pause
