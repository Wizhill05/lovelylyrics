@echo off
rem lovelylyrics command (Windows). The installer puts this file in
rem %LOCALAPPDATA%\lovelylyrics\bin, which it adds to your user PATH.
setlocal
set "PYTHONPATH=%LOCALAPPDATA%\lovelylyrics\app\helper"
"%LOCALAPPDATA%\lovelylyrics\app\venv\Scripts\python.exe" -m lovelylyrics.cli %*
endlocal & exit /b %ERRORLEVEL%
