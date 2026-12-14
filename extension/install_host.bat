@echo off
setlocal
python -I -B "%~dp0register_host.py" install
set "result=%errorlevel%"
pause
exit /b %result%
