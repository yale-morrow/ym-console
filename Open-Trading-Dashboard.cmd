@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Open-Trading-Dashboard.ps1" %*
if errorlevel 1 (
    echo.
    pause
)
