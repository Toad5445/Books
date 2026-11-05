@echo off
rem Starts the app with a console window, so any error messages are visible.
cd /d "%~dp0"
title Background Remover (debug)
if not exist .venv\Scripts\python.exe (
  echo  Run setup.bat first.
  pause
  exit /b 1
)
.venv\Scripts\python.exe app.py
pause
