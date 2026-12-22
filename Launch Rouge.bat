@echo off
rem Runs the Rouge engine from source (needs Python) with a console, for testing.
rem Normal use: the tray icon's "Open Rouge", or double-click "Rouge Engine.exe": both open it in the browser.
cd /d "%~dp0"
python viper_app.py %*
if errorlevel 1 pause
