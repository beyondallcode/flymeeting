' Launch Flymeeting without a console window.
' Requires the Windows Python Launcher with 64-bit Python 3.12 (same as start_meeting.bat).
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
appDir = fso.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = appDir
target = """" & appDir & "\main.py" & """"

On Error Resume Next
shell.Run "pyw.exe -3.12 " & target, 0, False
If Err.Number <> 0 Then
    MsgBox "Python 3.12 was not found. Install 64-bit Python 3.12 with the Windows Python Launcher (run 'py -0' to list installed versions). See README.md.", 48, "Flymeeting"
End If
