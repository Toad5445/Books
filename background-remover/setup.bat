@echo off
setlocal
cd /d "%~dp0"
title Background Remover setup

echo.
echo  === Background Remover setup ===
echo  This installs everything the app needs and downloads the AI model.
echo  It downloads about 2.5 GB and takes 5-15 minutes. You only need to do this once.
echo.

where py >nul 2>nul
if errorlevel 1 goto :nopython

set PYV=
for %%v in (3.12 3.13 3.11) do (
  if not defined PYV (
    py -%%v -c "import sys" >nul 2>nul && set PYV=%%v
  )
)
if not defined PYV goto :nopython

if not exist .venv (
  echo  Creating a private Python environment with Python %PYV%...
  py -%PYV% -m venv .venv || goto :fail
)

set PY=.venv\Scripts\python.exe
%PY% -m pip install --upgrade pip || goto :fail

echo.
echo  Installing the background remover and NVIDIA GPU support...
%PY% -m pip install -r requirements.txt || goto :fail

echo.
echo  Downloading the BiRefNet model (about 1 GB) and checking your graphics card...
%PY% -c "from engine import Engine; e = Engine(); print('  The model is ready on your', e.device)" || goto :fail

echo.
%PY% shortcuts.py || goto :fail

echo.
echo  All done! Double-click "Background Remover" on your desktop to start.
echo  To pin it: right-click the desktop icon, choose "Show more options",
echo  then "Pin to taskbar".
pause
exit /b 0

:nopython
echo  Python was not found. Install Python 3.12 from https://www.python.org/downloads/
echo  and tick "Add python.exe to PATH" during install, then run this again.
pause
exit /b 1

:fail
echo.
echo  Setup failed. Scroll up to see the error, or copy it to Claude for help.
pause
exit /b 1
