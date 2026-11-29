@echo off
rem Install or update Annotald 2 and Treebank Studio (Windows).
rem Double-click it, or run it in a terminal. It runs packages\install-windows.ps1.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0packages\install-windows.ps1"
set result=%errorlevel%
echo.
pause
exit /b %result%
