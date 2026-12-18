@echo off
setlocal
cd /d "%~dp0" || exit /b 1
rem Prefer the interpreter selected on PATH, including a configured CI version.
python -c "import sys; sys.exit(not (3, 11) <= sys.version_info[:2] <= (3, 14))" >nul 2>nul
if not errorlevel 1 goto python
where py >nul 2>nul
if errorlevel 1 goto failed
for %%V in (3.14 3.13 3.12 3.11) do (
    py -%%V -c "import sys" >nul 2>nul
    if not errorlevel 1 (
        py -%%V install.py
        goto done
    )
)
goto failed
:python
python install.py
:done
if errorlevel 1 goto failed
if not defined CI pause
exit /b 0
:failed
echo Setup failed. Check 64-bit Python 3.11-3.14 and your network connection.
if not defined CI pause
exit /b 1
