@echo off
rem Flymeeting launcher: project .venv only. Never fall back to py/python.
chcp 65001 >nul
@echo off
rem chcp above re-enables command echo on a real console; turn it off again.
cd /d "%~dp0"
set "VPY=%~dp0.venv\Scripts\python.exe"

if not exist "%VPY%" goto :missing_venv

"%VPY%" main.py
set "flymeeting_exit=%errorlevel%"
pause
exit /b %flymeeting_exit%

:missing_venv
echo [错误/ERROR] 未找到项目虚拟环境：.venv\Scripts\python.exe
echo [ERROR] Project virtual environment not found: .venv\Scripts\python.exe
echo 请先双击运行 install.bat 安装依赖。
echo Please run install.bat first to install dependencies.
echo 不会回退到系统 Python。
echo Will not fall back to system Python.
pause
exit /b 1
