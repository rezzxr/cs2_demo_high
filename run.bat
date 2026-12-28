@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion
title CS2 Vertical Highlight Maker

cd /d "%~dp0"

echo [1/4] Проверка Python...
where python >nul 2>&1
if errorlevel 1 (
    echo [ОШИБКА] Python не найден в PATH. Установите Python 3.11+ с python.org и отметьте "Add Python to PATH".
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo [2/4] Создание виртуального окружения .venv...
    python -m venv .venv
    if errorlevel 1 (
        echo [ОШИБКА] Не удалось создать виртуальное окружение.
        pause
        exit /b 1
    )
) else (
    echo [2/4] Виртуальное окружение .venv найдено.
)

echo [3/4] Проверка и установка зависимостей...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements.txt
if errorlevel 1 (
    echo [ОШИБКА] Не удалось установить зависимости из requirements.txt.
    pause
    exit /b 1
)

where ffmpeg >nul 2>&1
if errorlevel 1 (
    if exist "bin\ffmpeg.exe" (
        echo [OK] Найден локальный bin\ffmpeg.exe
    ) else (
        echo [ПРЕДУПРЕЖДЕНИЕ] ffmpeg не найден в PATH и в bin\ffmpeg.exe.
        echo   Быстрый экспорт .cfg/.vdm будет работать, а для сборки MP4 положите ffmpeg.exe в папку bin\.
    )
) else (
    echo [OK] ffmpeg найден в PATH.
)

echo [4/4] Запуск локального интерфейса http://127.0.0.1:8765 ...
start "" "http://127.0.0.1:8765"
".venv\Scripts\python.exe" -m uvicorn app.server:app --host 127.0.0.1 --port 8765
pause
