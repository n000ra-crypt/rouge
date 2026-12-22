' Starts the Looks helper (looks_server.py, http://127.0.0.1:8643) with no window.
' If it is already running, the second copy simply quits (the port is taken).
Set fso = CreateObject("Scripting.FileSystemObject")
here = fso.GetParentFolderName(WScript.ScriptFullName)
' Which Python: the one named in python.txt (a full path to pythonw.exe), else the normal one.
py = "pythonw.exe"
If fso.FileExists(here & "\python.txt") Then py = Trim(fso.OpenTextFile(here & "\python.txt").ReadLine)
Set sh = CreateObject("WScript.Shell")
sh.Run """" & py & """ -I """ & here & "\looks_server.py""", 0, False
