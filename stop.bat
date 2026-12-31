@echo off
cd /d "%~dp0"
echo Stopping Bitkub Bot on port 4500...
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":4500" ^| findstr "LISTENING"') do (
    echo Killing PID %%a
    taskkill /F /PID %%a
)
echo Done.
pause
