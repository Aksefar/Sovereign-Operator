@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if not exist ".venv\Scripts\python.exe" goto setup
if not exist ".venv\operator-ready" goto setup
if exist ".env" goto launch
:setup
call install.bat || exit /b 1
:launch
".venv\Scripts\python.exe" -m sovereign desktop %*
if errorlevel 1 goto failed
exit /b 0
:failed
echo Could not start Sovereign Operator. Run install.bat and check the port.
if not defined CI pause
exit /b 1
