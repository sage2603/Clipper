@echo off
setlocal enabledelayedexpansion
title ClipCutter Pro Studio
cd /d "%~dp0"

echo ============================================
echo   ClipCutter Pro Studio - Auto Launcher
echo ============================================
echo.

REM Prefer Python 3.12 or 3.13 if installed alongside 3.14, else any Python 3
set "PY_CMD="
py -3.12 -c "import sys" >nul 2>nul && set "PY_CMD=py -3.12"
if not defined PY_CMD (py -3.13 -c "import sys" >nul 2>nul && set "PY_CMD=py -3.13")
if not defined PY_CMD (py -3 -c "import sys" >nul 2>nul && set "PY_CMD=py -3")
if not defined PY_CMD (python -c "import sys" >nul 2>nul && set "PY_CMD=python")

if not defined PY_CMD (
    echo [ERROR] Python 3.10+ was not found on this PC.
    echo Please install Python from https://www.python.org/downloads/
    echo Make sure to check "Add Python to PATH" during installation.
    echo.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo Creating local virtual environment in .venv ...
    %PY_CMD% -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create virtual environment.
        pause
        exit /b 1
    )
)

".venv\Scripts\python.exe" -c "import fastapi, uvicorn, pydantic, python_multipart, yt_dlp, youtube_transcript_api, imageio_ffmpeg, PIL, numpy, httpx" >nul 2>nul
if errorlevel 1 (
    echo Installing required packages ^(first run may take 1-2 minutes^)...
    ".venv\Scripts\python.exe" -m pip install --upgrade pip
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 (
        echo Retrying core packages without optional chat-downloader...
        ".venv\Scripts\python.exe" -m pip install fastapi uvicorn pydantic python-multipart yt-dlp youtube-transcript-api imageio-ffmpeg pillow numpy httpx google-genai pytest
    )
)

echo.
echo Starting ClipCutter Pro Studio...
echo Your browser will open automatically once the server is ready.
".venv\Scripts\python.exe" main.py

if errorlevel 1 (
    echo.
    echo [ERROR] ClipCutter exited with an error. Check the message above.
)
pause
