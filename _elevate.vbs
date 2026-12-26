' Relaunch a program with administrator rights (UAC prompt).
' Why this file exists: pad2kb must run elevated to drive windows that are
' themselves elevated (NetEase UU Remote / GameViewer.exe). Windows blocks
' input injection from a normal-integrity process into an elevated one.
'
' Usage:  cscript //nologo _elevate.vbs "<program>" ["<args>"]
' Test:   cscript //nologo _elevate.vbs /test "<program>"   (only prints)
'
' NOTE: keep this file pure ASCII. cscript reads .vbs as ANSI unless the file
' is UTF-16LE with BOM; ASCII survives either way, Chinese does not.

Option Explicit

Dim args, shell, target, params
Set args = WScript.Arguments

If args.Count = 0 Then
    WScript.Echo "usage: _elevate.vbs <program>"
    WScript.Quit 2
End If

' dry run, used by the smoke test
If LCase(args(0)) = "/test" Then
    If args.Count >= 2 Then
        WScript.Echo "would elevate: " & args(1)
    Else
        WScript.Echo "would elevate: (nothing)"
    End If
    WScript.Quit 0
End If

target = args(0)
params = ""
If args.Count >= 2 Then params = args(1)

Set shell = CreateObject("Shell.Application")
On Error Resume Next
' "runas" raises the UAC prompt. 1 = normal window.
shell.ShellExecute target, params, "", "runas", 1
If Err.Number <> 0 Then
    WScript.Echo "elevation failed: " & Err.Description
    WScript.Quit 1
End If
WScript.Quit 0
