@echo off
chcp 65001 >nul
cd /d "%~dp0"
if exist "%~dp0.venv\Scripts\python.exe" (
    "%~dp0.venv\Scripts\python.exe" "%~dp0launcher.py"
) else (
    where py >nul 2>nul
    if not errorlevel 1 (
        py -3 "%~dp0launcher.py"
    ) else (
        where python >nul 2>nul
        if errorlevel 1 (
            echo Python 3.11 or newer is required. Install Python and run this file again.
            pause
            exit /b 1
        )
        python "%~dp0launcher.py"
    )
)
if errorlevel 1 pause
