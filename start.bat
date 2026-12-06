@echo off
cd /d "%~dp0"
title Bitkub Bot Server

echo.
echo  ========================================
echo   Bitkub Bot - Starting...
echo  ========================================
echo.

echo [1/2] Stopping old server on port 6000...
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":6000" ^| findstr "LISTENING"') do (
    taskkill /F /PID %%a >nul 2>&1
)
timeout /t 2 /nobreak >nul

echo [2/2] Starting server...
set RESTART=1
set OPEN_BROWSER=1
set PYTHONUNBUFFERED=1
python -u run.py

echo.
echo Server stopped.
pause
