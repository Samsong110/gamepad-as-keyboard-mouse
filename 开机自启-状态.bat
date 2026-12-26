@echo off
rem Show whether the logon task is installed and what it last did.
rem Pure ASCII on purpose (see the install file). No admin needed.
cd /d "%~dp0"
title pad2kb autostart - status

set PY=%LOCALAPPDATA%\Programs\Python\Python310\python.exe
if exist "%PY%" goto run
where python >nul 2>nul
if errorlevel 1 goto nopy
set PY=python

:run
"%PY%" autostart.py status
echo.
pause
exit /b

:nopy
echo Python 3.10 not found.
pause
exit /b
