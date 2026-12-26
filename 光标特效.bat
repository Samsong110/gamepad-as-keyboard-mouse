@echo off
rem cursor_fx launcher -- cursor glow / trail / click ripple for streaming.
rem Ctrl+C to stop. Config lives in config.json under "cursor_fx".
rem MUST use the system Python 3.10: it has Pillow. The python on PATH is
rem WorkBuddy's 3.13 and does not.
cd /d "%~dp0"
title cursor_fx -- press Ctrl+C to stop
set PY=%LOCALAPPDATA%\Programs\Python\Python310\python.exe
if exist "%PY%" goto run
where python >nul 2>nul
if errorlevel 1 goto nopy
set PY=python
goto run
:run
"%PY%" cursor_fx.py
pause
exit /b
:nopy
echo Python not found. Install Python 3.10 and retry.
pause
