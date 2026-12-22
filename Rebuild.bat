@echo off
rem Rebuilds Rouge.exe after you edit the .py files, then starts it again without opening the page.
rem ui.html edits need no rebuild: just refresh the page. Icons: run "python make_icons.py" first if you changed them.
cd /d "%~dp0"

echo Checking the code before touching anything...
python -m py_compile viper_app.py tray.py tray_state.py search_setup.py || goto broken

echo Building...
python -m PyInstaller --noconfirm Rouge.spec || goto failed

echo Swapping the running copy...
taskkill /IM Rouge.exe /F >nul 2>&1
timeout /t 2 /nobreak >nul
copy /Y "dist\Rouge.exe" . >nul || goto failed

start "" Rouge.exe --background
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
echo That didn't work (see above). Your Rouge.exe is still the previous version.
pause
exit /b 1
