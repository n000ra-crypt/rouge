@echo off
rem Runs Rouge from source (needs Python) with a console, for testing. Normal use: double-click Rouge.exe.
cd /d "%~dp0"
python viper_app.py %*
if errorlevel 1 pause
