' Launches start-app.bat from this script's own folder.
' First-time setup stays visible. Later runs stay hidden.
Option Explicit

Dim fso, shell, dir, bat
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

dir = fso.GetParentFolderName(WScript.ScriptFullName)
bat = dir & "\start-app.bat"

If ReadyToHide(shell, fso, dir) Then
    shell.Run "cmd /c """ & bat & """", 0, False
Else
    shell.Run "cmd /c """ & bat & """", 1, False
End If

Function ReadyToHide(shell, fso, dir)
    ReadyToHide = fso.FileExists(dir & "\backend\.venv\.deps_installed") _
        And fso.FolderExists(dir & "\frontend\node_modules") _
        And fso.FileExists(dir & "\backend\.venv\Scripts\python.exe") _
        And NodeIsInstalled(shell, fso)
End Function

Function NodeIsInstalled(shell, fso)
    Dim paths, i
    NodeIsInstalled = False
    paths = Array( _
        shell.ExpandEnvironmentStrings("%ProgramFiles%\nodejs\node.exe"), _
        shell.ExpandEnvironmentStrings("%ProgramFiles(x86)%\nodejs\node.exe"), _
        shell.ExpandEnvironmentStrings("%LocalAppData%\Programs\nodejs\node.exe"))
    For i = 0 To UBound(paths)
        If fso.FileExists(paths(i)) Then
            NodeIsInstalled = True
            Exit Function
        End If
    Next

    On Error Resume Next
    Dim exec, output
    Set exec = shell.Exec("cmd /c where node")
    If Err.Number = 0 Then
        output = LCase(exec.StdOut.ReadAll())
        If InStr(output, "node.exe") > 0 And InStr(output, "windowsapps") = 0 Then
            NodeIsInstalled = True
        End If
    End If
    On Error GoTo 0
End Function
