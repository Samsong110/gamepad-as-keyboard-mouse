@echo off
rem Install pad2kb as a silent logon task: admin rights, no window, no tray.
rem Keep this file PURE ASCII -- cmd parses .bat with the OEM code page (936
rem here), so Chinese text inside would shift bytes and break the commands.
cd /d "%~dp0"
title pad2kb autostart - install

net session >nul 2>&1
if not errorlevel 1 goto setpy
rem Marker guard: after this file relaunches itself elevated, never ask again.
if /i "%~1"=="--elevated" goto check
echo Asking for administrator rights... click YES on the UAC prompt.
if exist "%~dp0_elevate.vbs" cscript //nologo "%~dp0_elevate.vbs" "%~f0" "--elevated"
timeout /t 2 >nul
exit /b

:check
net session >nul 2>&1
if errorlevel 1 goto needadmin

:setpy
set PY=%LOCALAPPDATA%\Programs\Python\Python310\python.exe
if exist "%PY%" goto run
where python >nul 2>nul
if errorlevel 1 goto nopy
set PY=python

:run
"%PY%" autostart.py install
echo.
pause
exit /b

:needadmin
echo Still not elevated. Right-click this file and pick "Run as administrator".
pause
exit /b

:nopy
echo Python 3.10 not found. Install it first.
pause
exit /b
