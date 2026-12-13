@echo off
rem Keep the runtime extracted, like Rolimons App, for faster launches.
rem Only install application files; dist\data and dist\app.log are preserved.
cd /d "%~dp0"
python scripts\package_app.py
if errorlevel 1 exit /b 1
tasklist /fi "IMAGENAME eq UnifiedApp.exe" /nh | findstr /i "UnifiedApp.exe" >nul
if not errorlevel 1 (
  echo App is running. Build staged in build\startup-dist\UnifiedApp.
  exit /b 0
)
xcopy "build\startup-dist\UnifiedApp\_internal" "dist\_internal\" /e /i /y /q >nul
if errorlevel 1 exit /b 1
copy /y "build\startup-dist\UnifiedApp\UnifiedApp.exe" "dist\UnifiedApp.exe" >nul
if errorlevel 1 exit /b 1
echo Built dist\UnifiedApp.exe
