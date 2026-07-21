@echo off
rem Flymeeting console launcher. Prefer the Windows Python Launcher, then PATH.
cd /d "%~dp0"

where py >nul 2>nul
if %errorlevel%==0 (
    py -3 main.py
    goto :done
)

where python >nul 2>nul
if %errorlevel%==0 (
    python main.py
    goto :done
)

echo Python was not found. Install Python 3 and the dependencies described in README.md.

:done
pause
