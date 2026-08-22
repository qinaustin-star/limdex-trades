@echo off
echo ================================
echo Building CCID Fetcher EXE...
echo ================================

pyinstaller --noconfirm --onefile --windowed ^
--add-data "index.html;." ^
desktop_app.py

echo.
echo Build complete!
echo Your app is in the /dist folder.
pause