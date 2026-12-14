@echo off
rem Keep the runtime extracted, like Rolimons App, for faster launches.
rem Only install application files; dist\data and dist\app.log are preserved.
cd /d "%~dp0"
python tools\desktop_release.py start
if errorlevel 1 exit /b 1
python scripts\package_app.py
if errorlevel 1 exit /b 1
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install-build.ps1"
if errorlevel 1 exit /b 1
python tools\desktop_release.py finish
exit /b %errorlevel%
