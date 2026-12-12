@echo off
title YOLO Detection Platform
cd /d "%~dp0"

if not exist "runtime\python.exe" goto MISSING

"runtime\python.exe" "launcher_portable.py"
set CODE=%ERRORLEVEL%
if "%CODE%"=="0" goto DONE

echo.
echo ============================================================
echo   [START FAILED] exit code = %CODE%
echo   Please screenshot the error above and check these logs:
echo     %CD%\data\launcher.log
echo     %CD%\data\backend_console.log
echo     %CD%\app\backend\logs\app.log
echo   Window stays open. Press any key to close.
echo ============================================================
pause >nul
exit /b %CODE%

:MISSING
echo.
echo   [ERROR] runtime\python.exe not found. Please reinstall.
echo.
pause
exit /b 1

:DONE
exit /b 0
