@echo off
setlocal EnableDelayedExpansion
title CS2 Highlight Studio

cd /d "%~dp0"

echo [1/4] Checking Python...
where python >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python not found in PATH. Install Python 3.11+ from python.org and enable "Add Python to PATH".
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo [2/4] Creating virtual environment .venv...
    python -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create virtual environment.
        pause
        exit /b 1
    )
    echo [3/4] Installing dependencies from requirements.txt...
    ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
    if errorlevel 1 (
        echo [ERROR] Failed to install dependencies.
        pause
        exit /b 1
    )
) else (
    echo [2/4] Virtual environment .venv found.
    echo [3/4] Checking core dependencies...
    ".venv\Scripts\python.exe" -c "import fastapi, uvicorn, demoparser2" >nul 2>&1
    if errorlevel 1 (
        ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
        if errorlevel 1 (
            echo [ERROR] Failed to install dependencies.
            pause
            exit /b 1
        )
    )
)

where ffmpeg >nul 2>&1
if errorlevel 1 (
    if exist "bin\ffmpeg.exe" (
        echo [OK] Found local bin\ffmpeg.exe
    ) else (
        echo [WARN] ffmpeg not found in PATH or bin\ffmpeg.exe.
        echo        CFG/VDM export works; place ffmpeg.exe in bin\ for MP4 capture/encode.
    )
) else (
    echo [OK] ffmpeg found in PATH.
)

echo [4/4] Starting local server at http://127.0.0.1:8765 ...
start "" cmd /c "timeout /t 2 /nobreak >nul && start http://127.0.0.1:8765"
".venv\Scripts\python.exe" -m uvicorn app.server:app --host 127.0.0.1 --port 8765
pause
