' Launch Flymeeting without a console window.
' Uses project .venv only. Never falls back to pyw.exe / system Python.
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
appDir = fso.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = appDir

venvPythonw = appDir & "\.venv\Scripts\pythonw.exe"
If Not fso.FileExists(venvPythonw) Then
    MsgBox "Project virtual environment not found:" & vbCrLf & venvPythonw & vbCrLf & vbCrLf & _
        "Please run install.bat first." & vbCrLf & vbCrLf & _
        "Will not fall back to system Python." & vbCrLf & vbCrLf & _
        "If launch still fails after install, check logs under logs\." & vbCrLf & vbCrLf & _
        "未找到 .venv，请先运行 install.bat。不会回落系统 Python。失败时查看 logs\。", _
        48, "Flymeeting"
    WScript.Quit 1
End If

target = """" & appDir & "\main.py" & """"
cmd = """" & venvPythonw & """ " & target
shell.Run cmd, 0, False