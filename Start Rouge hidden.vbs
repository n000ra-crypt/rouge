' Runs at Windows sign-in (HKCU Run key "Rouge").
' 1. Starts the Rouge engine in the background (keeps the library up to date, serves the page).
' 2. Starts the tray icon (click it for status and Open / Start / Close).
' 3. Starts the picture-search helper (Viper.to Looks), if it's there.
Set fso = CreateObject("Scripting.FileSystemObject")
here = fso.GetParentFolderName(WScript.ScriptFullName)
Set sh = CreateObject("WScript.Shell")
' Safety net: even if a future viper_app.py forgets --background, Python's
' webbrowser module sends the URL to this do-nothing command instead of Zen.
sh.Environment("Process")("BROWSER") = "cmd.exe /c rem %s"
sh.Run """" & here & "\Rouge Engine.exe"" --background", 0, False
sh.Run """" & here & "\Rouge Tray.exe""", 1, False
looks = here & "\..\Viper.to Looks\Start Looks helper hidden.vbs"
If fso.FileExists(looks) Then sh.Run "wscript.exe """ & looks & """", 0, False
