@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
title SkillGap server - do not close
where py >nul 2>&1
if %errorlevel%==0 (
  echo Starting SkillGap with Python Launcher...
  py -3 server.py
) else (
  where python >nul 2>&1
  if %errorlevel%==0 (
    echo Starting SkillGap with Python...
    python server.py
  ) else (
    echo ERROR: Python not installed or not added to PATH.
    echo Install Python from https://www.python.org/downloads/
    echo Check "Add python.exe to PATH" during setup.
  )
)
echo.
echo Server stopped or failed. Error messages are above.
pause
