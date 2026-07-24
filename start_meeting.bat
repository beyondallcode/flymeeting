@echo off
chcp 65001 >nul
rem Flymeeting requires the Windows Python Launcher with 64-bit Python 3.12.
cd /d "%~dp0"

py -3.12 --version >nul 2>nul
if errorlevel 1 goto :missing_python

py -3.12 main.py
set "flymeeting_exit=%errorlevel%"
pause
exit /b %flymeeting_exit%

:missing_python
echo [错误] 未找到 Python 3.12。
echo 请安装 64 位 Python 3.12，并确保安装了 Windows Python Launcher。
echo 可运行 py -0 查看本机已安装并可用的 Python 版本。
pause
exit /b 1
