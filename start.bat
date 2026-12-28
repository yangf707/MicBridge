@echo off
cd /d "%~dp0"
if exist "%~dp01.2\1.2.exe" (
    start "" "%~dp01.2\1.2.exe"
    exit /b 0
)
if exist "%~dp0MicBridge.exe" (
    start "" "%~dp0MicBridge.exe"
    exit /b 0
)
for /f "delims=" %%P in ('where pythonw 2^>nul') do (
    start "" "%%P" main.py
    exit /b 0
)
start "" python main.py
exit /b 0
