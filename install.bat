@echo off
setlocal
cd /d "%~dp0" || exit /b 1
where py >nul 2>nul
if errorlevel 1 goto python
py -3 install.py
goto done
:python
python install.py
:done
if errorlevel 1 goto failed
if not defined CI pause
exit /b 0
:failed
echo Setup failed. Check Python 3.11+ and your network connection.
if not defined CI pause
exit /b 1
