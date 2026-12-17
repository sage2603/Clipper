@echo off
title ClipCutter Pro Studio
cd /d "%~dp0"
echo Starting ClipCutter Pro Studio...
echo Your browser will open automatically once the server is ready.
where python >nul 2>nul
if %errorlevel%==0 (
    python main.py
) else (
    py -3 main.py
)
pause
