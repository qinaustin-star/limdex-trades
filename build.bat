@echo off
rem --exclude-module numpy/PIL: setuptools 82's conditional import drags them in unneeded (2026-09)
cd /d "%~dp0"
python -m PyInstaller --onefile --windowed --name UnifiedApp ^
  --add-data "webui\templates;webui\templates" ^
  --add-data "webui\static;webui\static" ^
  --paths core --collect-all rolimons ^
  --exclude-module numpy ^
  --exclude-module PIL ^
  main.py
