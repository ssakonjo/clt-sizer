@echo off
rem Starts CLT Sizer in your browser. Open RFEM 6 first if you will run analyses.
cd /d "%~dp0.."
if not exist .venv\Scripts\clt-sizer.exe (
  echo CLT Sizer is not installed yet: run "Install CLT Sizer.bat" first.
  pause
  exit /b 1
)
echo Starting CLT Sizer... your browser will open. Keep this window open while you use it;
echo close it to stop the app.
.venv\Scripts\clt-sizer ui
pause
