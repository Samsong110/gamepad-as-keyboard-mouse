@echo off
cd /d "%~dp0"
python emergency_release.py
echo.
echo Done. Press any key to close.
pause >nul
