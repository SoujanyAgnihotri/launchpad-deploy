@echo off
title LaunchPad server
cd /d "%~dp0backend"
if not exist ".venv\Scripts\python.exe" (
  echo LaunchPad isn't set up yet. Run Setup.bat first.
  pause
  exit /b 1
)
echo LaunchPad is starting. Keep this window open while you deploy.
echo Your live apps stay online after you close it.
echo.
".venv\Scripts\python.exe" -m uvicorn main:app --port 8000
echo.
echo The server has stopped.
pause
