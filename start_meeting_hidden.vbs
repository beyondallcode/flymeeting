' Launch Flymeeting without a console window.
' Prefer the Windows Python Launcher, then pythonw from PATH.
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
appDir = fso.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = appDir
target = """" & appDir & "\main.py" & """"

On Error Resume Next
shell.Run "pyw.exe -3 " & target, 0, False
If Err.Number <> 0 Then
    Err.Clear
    shell.Run "pythonw.exe " & target, 0, False
    If Err.Number <> 0 Then
        MsgBox "Python was not found. Install Python 3 and the dependencies described in README.md.", 48, "Flymeeting"
    End If
End If
