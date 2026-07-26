@echo off
rem Flymeeting dependency installer: project-local .venv only.
rem Never call bare python / python3 / pip (Microsoft Store alias stubs).
rem No delayed expansion: check errorlevel immediately after each command.
chcp 65001 >nul
@echo off
rem chcp above re-enables command echo on a real console; turn it off again.
setlocal
cd /d "%~dp0"
set "ROOT=%~dp0"
set "LOG=%ROOT%install.log"
set "VPY=%ROOT%.venv\Scripts\python.exe"

rem Start a fresh log each run so a previous run's errors cannot mislead.
>"%LOG%" echo Flymeeting install started %DATE% %TIME%
>>"%LOG%" echo ROOT=%ROOT%
echo.
echo === Flymeeting 安装 / Install ===
echo 日志文件 / Log file: %LOG%
echo.

rem --- 1. Project root files ---
if not exist "%ROOT%requirements.txt" goto :err_no_req
if not exist "%ROOT%main.py" goto :err_no_main

rem --- 2. Write permission probe ---
break > "%ROOT%.write_test" 2>nul
if not exist "%ROOT%.write_test" goto :err_write
del "%ROOT%.write_test" >nul 2>nul

rem --- 3. Path risk warnings (non-blocking) ---
echo %CD%| find /i "OneDrive" >nul
if not errorlevel 1 goto :warn_onedrive
goto :after_onedrive
:warn_onedrive
echo [警告/WARN] 项目路径似乎在 OneDrive 下，同步可能破坏安装。
echo [WARN] Project path appears under OneDrive; sync can break installs.
>>"%LOG%" echo [WARN] OneDrive path
:after_onedrive

if not "%CD:~200,1%"=="" goto :warn_long
goto :after_long
:warn_long
echo [警告/WARN] 项目路径过长；若安装失败请移到更短的路径。
echo [WARN] Project path is very long; move to a shorter path if install fails.
>>"%LOG%" echo [WARN] long path
:after_long

rem Non-ASCII path is a warning only and is covered in README; not worth a
rem PowerShell dependency inside this script.

rem --- 4. 64-bit OS ---
if /i "%PROCESSOR_ARCHITECTURE%"=="AMD64" goto :os_arch_ok
if /i "%PROCESSOR_ARCHITEW6432%"=="AMD64" goto :os_arch_ok
goto :err_os_arch
:os_arch_ok

rem --- 5. Windows Python Launcher ---
where py >nul 2>nul
if errorlevel 1 goto :err_no_py

rem --- 6. py -3.12 runs ---
py -3.12 --version >> "%LOG%" 2>&1
if errorlevel 1 goto :err_no_312

rem --- 7. Version + 64-bit hard check; log sys.executable ---
py -3.12 -c "import struct,sys; print('executable=', sys.executable); print('version=', sys.version); raise SystemExit(0 if sys.version_info[:2]==(3,12) and struct.calcsize('P')*8==64 else 1)" >> "%LOG%" 2>&1
if errorlevel 1 goto :err_arch

rem --- 8. pip available (ensurepip once) ---
py -3.12 -m pip --version >> "%LOG%" 2>&1
if not errorlevel 1 goto :pip_ok
echo 未找到 pip，正在尝试 ensurepip...
echo pip missing; trying ensurepip...
>>"%LOG%" echo pip missing; trying ensurepip
py -3.12 -m ensurepip --upgrade >> "%LOG%" 2>&1
if errorlevel 1 goto :err_pip
py -3.12 -m pip --version >> "%LOG%" 2>&1
if errorlevel 1 goto :err_pip
:pip_ok

rem --- 9. Existing .venv: validate or rebuild ---
if not exist "%ROOT%.venv\Scripts\python.exe" goto :venv_rebuild
if not exist "%ROOT%.venv\pyvenv.cfg" goto :venv_rebuild
"%ROOT%.venv\Scripts\python.exe" -c "import struct,sys; raise SystemExit(0 if sys.prefix!=sys.base_prefix and sys.version_info[:2]==(3,12) and struct.calcsize('P')*8==64 else 1)" >> "%LOG%" 2>&1
if errorlevel 1 goto :venv_rebuild
echo 已有 .venv 可用（Python 3.12 64 位），将复用。
echo Existing .venv is valid (3.12 64-bit). Reusing it.
>>"%LOG%" echo Existing .venv valid
goto :venv_ready

:venv_rebuild
echo 正在用 py -3.12 创建 / 重建 .venv ...
echo Creating / recreating .venv with py -3.12 ...
>>"%LOG%" echo Recreating .venv
if not exist "%ROOT%.venv\" goto :venv_create
rmdir /s /q "%ROOT%.venv"
if exist "%ROOT%.venv\" goto :err_rmdir
:venv_create
py -3.12 -m venv "%ROOT%.venv" >> "%LOG%" 2>&1
if errorlevel 1 goto :err_venv

:venv_ready
rem --- 10. Bind VPY ---
if not exist "%VPY%" goto :err_vpy_missing

rem --- 11. pip install ---
echo 正在向 .venv 安装依赖 ...
echo Installing requirements into .venv ...
echo.
echo   大约需要 3–5 分钟，期间窗口可能完全没有输出，这是正常的。
echo   This takes about 3-5 minutes and prints NOTHING while it works.
echo   请勿关闭窗口。完整 pip 输出正在写入 install.log。
echo   A silent window is normal. Do NOT close it.
echo   Full pip output is being written to install.log.
echo.
>>"%LOG%" echo pip install -r requirements.txt
"%VPY%" -m pip install -r "%ROOT%requirements.txt" >> "%LOG%" 2>&1
if errorlevel 1 goto :err_pip_install

rem --- 12-13. Gates ---
if not exist "%VPY%" goto :err_gate_vpy

"%VPY%" -c "import struct,sys; raise SystemExit(0 if sys.prefix!=sys.base_prefix and sys.version_info[:2]==(3,12) and struct.calcsize('P')*8==64 else 1)" >> "%LOG%" 2>&1
if errorlevel 1 goto :err_gate_ver

"%VPY%" -c "import numpy; p=numpy.__file__.replace('/','\\').lower(); print('numpy=', p); raise SystemExit(0 if '.venv' in p else 1)" >> "%LOG%" 2>&1
if errorlevel 1 goto :err_gate_numpy

"%VPY%" -c "import numpy,onnxruntime,soundfile,librosa,keyboard,pyaudiowpatch,gguf,faster_whisper; print('smoke imports ok')" >> "%LOG%" 2>&1
if errorlevel 1 goto :err_gate_smoke

rem --- 14. First-run config: the app cannot start without config.json ---
if exist "%ROOT%config.json" goto :config_ready
if not exist "%ROOT%config.example.json" goto :err_no_example
copy /y "%ROOT%config.example.json" "%ROOT%config.json" >nul 2>nul
if not exist "%ROOT%config.json" goto :err_config_copy
echo 已从 config.example.json 创建 config.json（首次安装）。
echo Created config.json from config.example.json (first install).
>>"%LOG%" echo created config.json from example
goto :config_done
:config_ready
echo 已有 config.json，保留不动。
echo Existing config.json kept as is.
>>"%LOG%" echo config.json already present
:config_done

echo.
echo === 安装成功 / Install succeeded ===
echo 依赖已隔离安装在：%ROOT%.venv
echo Dependencies are isolated in: %ROOT%.venv
echo 系统 Python 未被修改。
echo The system Python installation was not modified.
echo.
echo 配置文件 / Config file: %ROOT%config.json
echo 需要换引擎或改热键时编辑它 / Edit it to switch engine or hotkeys.
echo.
echo 接下来 / Next steps:
echo   1. 下载模型，例如 / Download a model, for example:
echo      .venv\Scripts\python.exe -m app.download_models qwen
echo   2. 启动程序 / Start the app:  start_meeting.bat
echo.
>>"%LOG%" echo SUCCESS
pause
exit /b 0

:err_no_example
echo [错误/ERROR] 缺少 config.example.json，无法创建初始配置。项目文件不完整。
echo [ERROR] config.example.json is missing; cannot create the initial config.
echo 请重新下载或重新 clone 项目。/ Re-download or re-clone the project.
>>"%LOG%" echo [ERROR] config.example.json missing
goto :fail

:err_config_copy
echo [错误/ERROR] 无法创建 config.json。请检查文件夹写入权限。
echo [ERROR] Could not create config.json. Check folder write permission.
>>"%LOG%" echo [ERROR] config.json copy failed
goto :fail

:err_no_req
echo [错误/ERROR] 未找到 requirements.txt。请在 Flymeeting 项目根目录运行本脚本。
echo [ERROR] requirements.txt not found. Run from the Flymeeting project root.
>>"%LOG%" echo [ERROR] requirements.txt missing
goto :fail

:err_no_main
echo [错误/ERROR] 未找到 main.py。请在 Flymeeting 项目根目录运行本脚本。
echo [ERROR] main.py not found. Run from the Flymeeting project root.
>>"%LOG%" echo [ERROR] main.py missing
goto :fail

:err_write
echo [错误/ERROR] 无法写入此文件夹（权限不足或只读）。
echo [ERROR] Cannot write to this folder (permission or read-only).
>>"%LOG%" echo [ERROR] write probe failed
goto :fail

:err_os_arch
echo [错误/ERROR] 需要 64 位 Windows。
echo [ERROR] 64-bit Windows is required.
>>"%LOG%" echo [ERROR] not 64-bit OS
goto :fail

:err_no_py
echo [错误/ERROR] 未找到 Windows Python 启动器 "py"。
echo [ERROR] Windows Python Launcher "py" not found.
echo 请从 https://www.python.org/downloads/ 安装 64 位 Python 3.12。
echo Install 64-bit Python 3.12 from https://www.python.org/downloads/
echo 安装时勾选 Python launcher。不要使用微软商店的 Python 占位程序。
echo Enable the Python launcher. Do NOT use the Microsoft Store Python stub.
>>"%LOG%" echo [ERROR] py launcher missing
goto :fail

:err_no_312
echo [错误/ERROR] 未检测到 Python 3.12（py -3.12 失败）。
echo [ERROR] Python 3.12 not found via "py -3.12".
echo 请从 python.org 安装 64 位 Python 3.12，安装时勾选 "Add python.exe to PATH" 与 Python launcher。
echo Install 64-bit Python 3.12 from python.org (enable launcher and PATH options).
>>"%LOG%" echo [ERROR] py -3.12 --version failed
goto :fail

:err_arch
echo [错误/ERROR] 需要恰好 64 位 CPython 3.12。请查看 install.log 中的 sys.executable。
echo [ERROR] Need exactly 64-bit CPython 3.12. See install.log for sys.executable.
>>"%LOG%" echo [ERROR] version/arch check failed
goto :fail

:err_pip
echo [错误/ERROR] 当前 Python 3.12 没有可用的 pip。请使用 python.org 完整安装包。
echo [ERROR] pip is not available on this Python 3.12 install. Use the full python.org installer.
>>"%LOG%" echo [ERROR] pip unavailable
goto :fail

:err_rmdir
echo [错误/ERROR] 无法删除旧的 .venv。请先关闭 Flymeeting 后重试。
echo [ERROR] Could not remove old .venv. Close Flymeeting and retry.
>>"%LOG%" echo [ERROR] rmdir .venv failed
goto :fail

:err_venv
echo [错误/ERROR] 创建 .venv 失败。请检查杀毒软件排除项与 install.log。
echo [ERROR] Failed to create .venv. Check antivirus exclusions and install.log.
>>"%LOG%" echo [ERROR] venv create failed
goto :fail

:err_vpy_missing
echo [错误/ERROR] 创建 venv 后缺少 .venv\Scripts\python.exe（可能被杀毒软件拦截）。
echo [ERROR] .venv\Scripts\python.exe missing after venv create (antivirus?).
>>"%LOG%" echo [ERROR] VPY missing after create
goto :fail

:err_pip_install
echo [错误/ERROR] pip 安装依赖失败。
echo [ERROR] pip install failed.
echo 常见原因：网络超时、公司代理/证书拦截、自定义 pip 源、杀毒软件。
echo Common causes: network timeout, corporate proxy/MITM certs, custom pip index, antivirus.
echo 完整输出见 / See full output in: %LOG%
>>"%LOG%" echo [ERROR] pip install failed
goto :fail

:err_gate_vpy
echo [错误/ERROR] 门禁：安装后找不到 python.exe。
echo [ERROR] Gate: python.exe missing after install.
>>"%LOG%" echo [ERROR] gate: VPY missing
goto :fail

:err_gate_ver
echo [错误/ERROR] 门禁：解释器不是位于 venv 内的 64 位 Python 3.12。
echo [ERROR] Gate: interpreter is not 64-bit Python 3.12 inside a venv.
>>"%LOG%" echo [ERROR] gate: version/venv check
goto :fail

:err_gate_numpy
echo [错误/ERROR] 门禁：numpy 未安装在 .venv 内（存在污染系统环境的风险）。
echo [ERROR] Gate: numpy is not installed inside .venv (system pollution risk).
>>"%LOG%" echo [ERROR] gate: numpy not in .venv
goto :fail

:err_gate_smoke
echo [错误/ERROR] 门禁：必要软件包导入失败。详见：%LOG%
echo [ERROR] Gate: smoke import of required packages failed. See: %LOG%
>>"%LOG%" echo [ERROR] gate: smoke import
goto :fail

:fail
echo.
echo === 安装失败 / Install FAILED ===
echo 请查看日志 / See log: %LOG%
echo.
echo 注意：该日志含本机路径与 Python 安装路径（通常包含你的 Windows 用户名），
echo 以及 pip 使用的镜像源与代理。外发或贴到公开 issue 前请先自行检查删改。
echo Note: this log contains local paths, your Python install path (usually
echo including your Windows username), and the pip index/proxy in use.
echo Review and redact it before sharing or posting it publicly.
echo.
echo 请勿改用系统 Python 或裸 "python" 命令绕过本安装器。
echo Do not use system Python / bare "python" to work around this.
>>"%LOG%" echo FAILED
pause
exit /b 1
