@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if not exist ".venv\Scripts\python.exe" goto failed
".venv\Scripts\python.exe" -m sovereign desktop %*
if errorlevel 1 goto failed
exit /b 0
:failed
echo Could not start Sovereign Operator. Run install.bat and check the port.
if not defined CI pause
exit /b 1
