@echo off
rem lovelylyrics command (Windows). The installer puts this file in
rem %LOCALAPPDATA%\lovelylyrics\bin, which it adds to your user PATH.
setlocal
set "LYL_APP=%LOCALAPPDATA%\lovelylyrics\app"
set "LYL_MARK=%LOCALAPPDATA%\lovelylyrics\uninstall-pending"
set "PYTHONPATH=%LYL_APP%\helper"
"%LYL_APP%\venv\Scripts\python.exe" -m lovelylyrics.cli %*
set "LYL_RC=%ERRORLEVEL%"
if not exist "%LYL_MARK%" endlocal & exit /b %LYL_RC%
rem "lyly uninstall" ran: Python has exited now, so its files can be deleted, and this one too.
rmdir /s /q "%LYL_APP%" 2>nul
del /f /q "%LYL_MARK%" 2>nul
rem Both commands run from this one already-read line, so cmd never reads the deleted file again.
endlocal & del /f /q "%~f0" & exit /b 0

