@echo off
rem Checks settings, the API key and the connection to RFEM (open RFEM first).
cd /d "%~dp0.."
.venv\Scripts\clt-sizer check -c config.toml
pause
