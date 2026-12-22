@echo off
rem Rebuilds "Rouge Engine.exe" and "Rouge Tray.exe" after you edit the .py files,
rem then starts them again in the background. ui.html edits need no rebuild:
rem just refresh the page. Icons: run "python make_icons.py" first if you changed them.
cd /d "%~dp0"

echo Checking the code before touching anything...
python -m py_compile viper_app.py || goto broken
python -m py_compile viper_status.pyw || goto broken

echo Stopping the running copy...
taskkill /IM "Rouge Engine.exe" /F >nul 2>&1
taskkill /IM "Rouge Tray.exe" /F >nul 2>&1
timeout /t 2 /nobreak >nul

echo Building...
python -m PyInstaller --noconfirm "Rouge Engine.spec" || goto failed
python -m PyInstaller --noconfirm "Rouge Tray.spec" || goto failed
copy /Y "dist\Rouge Engine.exe" . >nul || goto failed
copy /Y "dist\Rouge Tray.exe" . >nul || goto failed

echo Starting it again in the background...
wscript "Start Rouge hidden.vbs"
echo Done.
timeout /t 3 >nul
exit /b 0

:broken
echo.
echo The code has an error (see above). Nothing was stopped or rebuilt.
pause
exit /b 1

:failed
echo.
echo The build failed. The previous version is still in place - starting it again.
wscript "Start Rouge hidden.vbs"
pause
exit /b 1
