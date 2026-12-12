@echo off
title Stop YOLO Detection Platform
cd /d "%~dp0"
"runtime\python.exe" "launcher_portable.py" --stop
echo.
timeout /t 3 >nul
