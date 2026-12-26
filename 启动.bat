@echo off
rem pad2kb launcher -- press Ctrl+C to stop (closing the window may leave keys stuck)
rem MUST use the system Python 3.10: it has sounddevice / numpy / faster_whisper.
rem The python on PATH is WorkBuddy's 3.13 and has none of them.
rem
rem Runs elevated on purpose: Windows blocks input injection from a normal
rem process into an elevated window. Measured 2026-11-03 on this machine,
rem these are ALL running elevated:
rem   finderlive.exe / finderliveobs.exe  (WeChat Channels live companion)
rem   GameViewer.exe                      (NetEase UU Remote)
rem Inside those windows a normal pad2kb cannot move the cursor at all --
rem SendInput returns 1 but moves 0 px, and SetCursorPos is blocked too.
cd /d "%~dp0"
title pad2kb -- press Ctrl+C to stop

net session >nul 2>&1
if not errorlevel 1 goto setpy
rem Marker guard: if this instance was started by the elevation below, never
rem ask again. Some machines have the Server service disabled, which makes
rem "net session" fail even when we ARE admin -- without this guard that would
rem ping-pong UAC prompts forever.
if /i "%~1"=="--elevated" goto setpy
echo Asking for administrator rights...
echo Needed for elevated windows: WeChat Channels live companion, UU Remote.
if exist "%~dp0_elevate.vbs" cscript //nologo "%~dp0_elevate.vbs" "%~f0" "--elevated"
if not errorlevel 1 exit /b
echo UAC was declined. Starting anyway -- cursor will freeze inside those windows.
rem Tell pad2kb not to ask a second time; one prompt per launch is enough.
set PAD2KB_NO_ELEVATE=1

:setpy
set PY=%LOCALAPPDATA%\Programs\Python\Python310\python.exe
if exist "%PY%" goto run
where python >nul 2>nul
if errorlevel 1 goto nopy
set PY=python
goto run
:run
rem cursor fx runs as its own process: if it dies, key mapping keeps working
rem (it refuses to start twice, so opening this script again will not stack rings)
if exist cursor_fx.py start "" /min "%PY%" cursor_fx.py
"%PY%" pad2kb.py
set RC=%ERRORLEVEL%
rem Exit code 7 = another instance took over (we were asked to quit).
rem In that case a new window is already doing the job -- do not sit at "pause"
rem and make the user think this one is still running.
if "%RC%"=="7" (
  echo.
  echo Another instance took over - this window can be closed.
  timeout /t 3 >nul
  exit /b
)
echo.
echo pad2kb has exited ^(code %RC%^).
echo If this was Ctrl+C, that is normal.
echo If you saw an ERROR / WARN line above, screenshot it and send it over.
pause
exit /b
:nopy
echo Python not found. Install Python 3.10 and retry.
pause
