@echo off
chcp 65001 >nul
@echo off
cd /d "%~dp0"
if not exist ".flymeeting-candidate" goto :wrong_tree
wscript.exe "%~dp0start_meeting_hidden.vbs"
exit /b %errorlevel%

:wrong_tree
echo [错误/ERROR] 此入口只能从含 .flymeeting-candidate 的候选程序槽运行。
echo This launcher requires a candidate application tree.
pause
exit /b 1
