@echo off
cd /d "%~dp0"
echo Stopping Bitkub Bot on port 6000...
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":6000" ^| findstr "LISTENING"') do (
    echo Killing PID %%a
    taskkill /F /PID %%a
)
echo Done.
pause
