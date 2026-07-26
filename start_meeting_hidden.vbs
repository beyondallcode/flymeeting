' Launch Flymeeting without a console window.
' Uses project .venv only. Never falls back to pyw.exe / system Python.
' A hidden launch shows no console, so anything that would only surface as a
' Python traceback must be checked here or the user sees nothing at all.
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
appDir = fso.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = appDir

venvPythonw = appDir & "\.venv\Scripts\pythonw.exe"
If Not fso.FileExists(venvPythonw) Then
    MsgBox "Project virtual environment not found:" & vbCrLf & venvPythonw & vbCrLf & vbCrLf & _
        "Please run install.bat first." & vbCrLf & vbCrLf & _
        "Will not fall back to system Python." & vbCrLf & vbCrLf & _
        "未找到 .venv，请先运行 install.bat。不会回落系统 Python。", _
        48, "Flymeeting"
    WScript.Quit 1
End If

configPath = appDir & "\config.json"
If Not fso.FileExists(configPath) Then
    MsgBox "Configuration file not found:" & vbCrLf & configPath & vbCrLf & vbCrLf & _
        "Run install.bat to create it, or copy config.example.json to config.json." & vbCrLf & vbCrLf & _
        "未找到 config.json。请运行 install.bat 自动创建，" & _
        "或手动把 config.example.json 复制为 config.json。", _
        48, "Flymeeting"
    WScript.Quit 1
End If

target = """" & appDir & "\main.py" & """"
cmd = """" & venvPythonw & """ " & target
shell.Run cmd, 0, False