@echo off
cd /d "%~dp0"
python -m PyInstaller --onefile --windowed --name UnifiedApp ^
  --add-data "webui\templates;webui\templates" ^
  --add-data "webui\static;webui\static" ^
  --paths core --collect-all rolimons ^
  main.py
