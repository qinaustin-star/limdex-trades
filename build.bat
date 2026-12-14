@echo off
rem Keep the runtime extracted, like Rolimons App, for faster launches.
rem Only install application files; dist\data and dist\app.log are preserved.
cd /d "%~dp0"
python tools\desktop_release.py start
if errorlevel 1 exit /b 1
rem Never collect optional DLLs or utilities from other apps on PATH.
setlocal
for %%I in (python.exe) do set "BUILD_PYTHON=%%~$PATH:I"
if not defined BUILD_PYTHON exit /b 1
set "PATH=%SystemRoot%\System32;%SystemRoot%"
set "PYTHONPATH="
set "PYTHONNOUSERSITE=1"
"%BUILD_PYTHON%" scripts\package_app.py
if errorlevel 1 exit /b 1
endlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install-build.ps1"
if errorlevel 1 exit /b 1
python tools\desktop_release.py finish
exit /b %errorlevel%
