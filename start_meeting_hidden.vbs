' Launch Flymeeting without a console window.
' Uses project .venv only. Never falls back to pyw.exe / system Python.
' A hidden launch shows no console, so anything that would only surface as a
' Python traceback must be checked here or the user sees nothing at all.
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
appDir = fso.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = appDir
launcherLog = shell.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\Flymeeting-launcher.log"
shell.Environment("PROCESS")("PYTHONDONTWRITEBYTECODE") = "1"

Sub Fail(code, message)
    On Error Resume Next
    Set logHandle = fso.OpenTextFile(launcherLog, 8, True)
    logHandle.WriteLine Now & " [launcher] " & code
    logHandle.Close
    On Error GoTo 0
    MsgBox message, 48, "Flymeeting"
    WScript.Quit 1
End Sub

candidateMarker = appDir & "\.flymeeting-candidate"
developmentMarker = appDir & "\.flymeeting-development"
gitMarker = appDir & "\.git"
isCandidate = fso.FileExists(candidateMarker)
isDevelopment = fso.FileExists(developmentMarker) Or fso.FileExists(gitMarker) Or _
    fso.FolderExists(gitMarker) Or fso.FileExists(appDir & "\install.bat")

versionFile = appDir & "\VERSION.json"
declaresCandidate = False
If fso.FileExists(versionFile) Then
    Set versionHandle = fso.OpenTextFile(versionFile, 1, False)
    versionText = LCase(versionHandle.ReadAll)
    versionHandle.Close
    Set channelPattern = CreateObject("VBScript.RegExp")
    channelPattern.IgnoreCase = True
    channelPattern.Pattern = Chr(34) & "version_channel" & Chr(34) & _
        "[ \t\r\n]*:[ \t\r\n]*" & Chr(34) & "candidate" & Chr(34)
    declaresCandidate = channelPattern.Test(versionText)
End If
If declaresCandidate And Not isCandidate Then
    Fail "CANDIDATE_MARKER_MISSING", _
        "Candidate package marker is missing. Flymeeting will not fall back to stable data." & _
        vbCrLf & vbCrLf & "候选包标记缺失，已拒绝回落稳定版数据。"
End If

If isCandidate Then
    localData = shell.ExpandEnvironmentStrings("%LOCALAPPDATA%")
    shell.Environment("PROCESS")("FLYMEETING_RUNTIME_PROFILE") = "candidate"
    shell.Environment("PROCESS")("FLYMEETING_DATA_ROOT") = localData & "\Flymeeting-candidate"
    shell.Environment("PROCESS")("FLYMEETING_DICTIONARY_PATH") = _
        localData & "\Flymeeting-candidate\dictionary_local.json"
End If

If isCandidate Or Not isDevelopment Then
    If Not fso.FileExists(versionFile) Then
        Fail "VERSION_JSON_MISSING", _
            "Missing VERSION.json. Refusing to start a release package with unknown identity."
    End If
    runtimeIdFile = appDir & "\RUNTIME_ID.txt"
    If Not fso.FileExists(runtimeIdFile) Then
        Fail "RUNTIME_ID_MISSING", "Missing RUNTIME_ID.txt. Runtime version will not be guessed."
    End If
    Set runtimeIdHandle = fso.OpenTextFile(runtimeIdFile, 1, False)
    runtimeId = Trim(runtimeIdHandle.ReadLine)
    runtimeIdHandle.Close
    Set runtimeIdPattern = CreateObject("VBScript.RegExp")
    runtimeIdPattern.Pattern = "^[a-z0-9][a-z0-9._-]{0,63}$"
    If Not runtimeIdPattern.Test(runtimeId) Then
        Fail "RUNTIME_ID_INVALID", "RUNTIME_ID.txt is invalid. Runtime version will not be guessed."
    End If
    runtimeRoot = fso.GetParentFolderName(appDir) & "\runtimes\" & runtimeId
    venvPythonw = runtimeRoot & "\Scripts\pythonw.exe"
    installHint = "Please run install-runtime.ps1 first."
Else
    venvPythonw = appDir & "\.venv\Scripts\pythonw.exe"
    installHint = "Please run install.bat first."
End If
If Not fso.FileExists(venvPythonw) Then
    Fail "PYTHON_RUNTIME_MISSING", _
        "Flymeeting Python runtime not found:" & vbCrLf & venvPythonw & vbCrLf & vbCrLf & _
        installHint & vbCrLf & vbCrLf & _
        "Will not fall back to development or system Python." & vbCrLf & vbCrLf & _
        "未找到 Flymeeting Python 运行库。不会回落开发或系统 Python。"
End If

target = """" & appDir & "\main.py" & """"
cmd = """" & venvPythonw & """ " & target
exitCode = shell.Run(cmd, 0, True)
If exitCode <> 0 Then
    Fail "APP_EXIT_" & CStr(exitCode), _
        "Flymeeting exited with an error (code " & CStr(exitCode) & ")." & vbCrLf & _
        "Diagnostic launcher log:" & vbCrLf & launcherLog & vbCrLf & vbCrLf & _
        "飞会启动失败，诊断入口可显示更完整的错误信息。"
End If
