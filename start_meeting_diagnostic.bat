@echo off
rem Visible diagnostic entry. The default user entry is start_meeting_hidden.vbs.
call "%~dp0start_meeting.bat"
exit /b %errorlevel%
