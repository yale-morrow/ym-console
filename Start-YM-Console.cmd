@echo off
setlocal
set "PYW=C:\Python314\pythonw.exe"
for /f "delims=" %%I in ('where pythonw.exe 2^>nul') do (
    set "PYW=%%I"
    goto :found
)
:found
start "" "%PYW%" "%~dp0desktop_app.py" %*
