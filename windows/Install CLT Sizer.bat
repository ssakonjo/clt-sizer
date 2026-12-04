@echo off
rem Installs CLT Sizer on this laptop (once). Needs Python 3.12 from python.org.
setlocal
cd /d "%~dp0.."

py -3.12 --version >nul 2>nul
if errorlevel 1 (
  echo Python 3.12 was not found.
  echo Install it from https://www.python.org/downloads/ ^(Windows installer, 64-bit^),
  echo tick "Add python.exe to PATH", then run this file again.
  pause
  exit /b 1
)

if not exist .venv (
  echo Creating the Python environment in %CD%\.venv ...
  py -3.12 -m venv .venv || goto :failed
)

echo.
echo The Dlubal API package must match your RFEM version.
echo In RFEM: Help ^> Info shows e.g. "RFEM 6.13.0009" - type 6.13 below.
set "RFEMVER="
set /p RFEMVER=RFEM version (e.g. 6.13), or Enter to skip: 
set "DLUBAL="
if not "%RFEMVER%"=="" (
  for /f "tokens=2 delims=." %%a in ("%RFEMVER%") do set "DLUBAL=dlubal.api~=2.%%a.0"
)

.venv\Scripts\python -m pip install --upgrade pip || goto :failed
.venv\Scripts\python -m pip install -e ".[all]" %DLUBAL% || goto :failed

if not exist config.toml .venv\Scripts\clt-sizer init-config

echo.
echo Installed. Next:
echo   1. Edit config.toml here: set the path of the RFEM template (.rf6).
echo   2. Save your own Dlubal API key (see README, "API key").
echo   3. Start the app with "Start CLT Sizer.bat".
pause
exit /b 0

:failed
echo.
echo Something went wrong above. Send a screenshot of this window to whoever set this up.
pause
exit /b 1
