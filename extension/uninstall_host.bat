@echo off
setlocal
python -I -B "%~dp0register_host.py" remove
set "result=%errorlevel%"
pause
exit /b %result%
