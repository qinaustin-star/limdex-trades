@echo off
cd /d "%~dp0"
python -m PyInstaller --onefile --windowed --name UnifiedApp ^
  --add-data "webui\templates;webui\templates" ^
  --add-data "webui\static;webui\static" ^
  --add-data "webui\robux_icon.png;webui" ^
  --add-data "webui\projected_icon.png;webui" ^
  --paths core --collect-all rolimons ^
  --exclude-module torch --exclude-module torchvision --exclude-module cv2 --exclude-module onnxruntime --exclude-module pandas --exclude-module scipy --exclude-module transformers --exclude-module imageio --exclude-module imageio_ffmpeg --exclude-module duckdb --exclude-module openpyxl --exclude-module matplotlib ^
  main.py
