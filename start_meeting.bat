@echo off
rem Flymeeting launcher: project .venv only. Never fall back to py/python.
chcp 65001 >nul
@echo off
rem chcp above re-enables command echo on a real console; turn it off again.
cd /d "%~dp0"
set "PYTHONDONTWRITEBYTECODE=1"
if exist ".flymeeting-candidate" goto :candidate_runtime
if exist ".git" goto :development_runtime
if exist ".flymeeting-development" goto :development_runtime
if exist "install.bat" goto :development_runtime
if exist "VERSION.json" %SystemRoot%\System32\findstr.exe /i /r /c:"\"version_channel\"[ ]*:[ ]*\"candidate\"" "VERSION.json" >nul && goto :missing_candidate_marker
goto :versioned_runtime

:development_runtime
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

:candidate_runtime
set "FLYMEETING_RUNTIME_PROFILE=candidate"
set "FLYMEETING_DATA_ROOT=%LOCALAPPDATA%\Flymeeting-candidate"
set "FLYMEETING_DICTIONARY_PATH=%LOCALAPPDATA%\Flymeeting-candidate\dictionary_local.json"

:versioned_runtime
if not exist "%~dp0VERSION.json" goto :missing_version_json
if not exist "%~dp0RUNTIME_ID.txt" goto :missing_runtime_id
set /p "FLYMEETING_RUNTIME_ID="<"%~dp0RUNTIME_ID.txt"
if not defined FLYMEETING_RUNTIME_ID goto :missing_runtime_id
if not "%FLYMEETING_RUNTIME_ID:~64,1%"=="" goto :missing_runtime_id
echo(%FLYMEETING_RUNTIME_ID%| %SystemRoot%\System32\findstr.exe /r /x "[a-z0-9][a-z0-9._-]*" >nul
if errorlevel 1 goto :missing_runtime_id
set "VPY=%~dp0..\runtimes\%FLYMEETING_RUNTIME_ID%\Scripts\python.exe"
if not exist "%VPY%" goto :missing_release_runtime
"%VPY%" main.py
set "flymeeting_exit=%errorlevel%"
pause
exit /b %flymeeting_exit%

:missing_release_runtime
echo [错误/ERROR] 未找到 Flymeeting release runtime：%VPY%
echo Release runtime missing. Run install-runtime.ps1; the app will not fall back to development or system Python.
pause
exit /b 1

:missing_runtime_id
echo [错误/ERROR] RUNTIME_ID.txt 缺失或无效，拒绝猜测运行库版本。
echo Missing or invalid RUNTIME_ID.txt. Runtime version will not be guessed.
pause
exit /b 1

:missing_candidate_marker
echo [错误/ERROR] 此包声明为 candidate，但 .flymeeting-candidate 标记缺失，拒绝启动。
echo Candidate package marker is missing. Refusing to fall back to stable data.
pause
exit /b 1

:missing_version_json
echo [错误/ERROR] VERSION.json 缺失，拒绝启动身份不明的发布包。
echo Missing VERSION.json. Refusing to start a release package with unknown identity.
pause
exit /b 1
