@echo off
rem Build into build\dist, then copy over dist\UnifiedApp.exe.
rem Staging keeps dist\data and dist\app.log; deleting the staged EXE
rem forces PyInstaller to relink even when its cached inputs are unchanged.
cd /d "%~dp0"
if exist "build\dist\UnifiedApp.exe" del /q "build\dist\UnifiedApp.exe"
python -m PyInstaller --onefile --windowed --noconfirm --name UnifiedApp ^
  --distpath "build\dist" --workpath "build\work" ^
  --add-data "webui\templates;webui\templates" ^
  --add-data "webui\static;webui\static" ^
  --add-data "webui\robux_icon.png;webui" ^
  --add-data "webui\projected_icon.png;webui" ^
  --paths core --collect-all rolimons ^
  --exclude-module torch --exclude-module torchvision --exclude-module cv2 --exclude-module onnxruntime --exclude-module pandas --exclude-module scipy --exclude-module transformers --exclude-module imageio --exclude-module imageio_ffmpeg --exclude-module duckdb --exclude-module openpyxl --exclude-module matplotlib ^
  main.py
if errorlevel 1 exit /b 1
copy /y "build\dist\UnifiedApp.exe" "dist\UnifiedApp.exe" >nul
echo Built dist\UnifiedApp.exe
