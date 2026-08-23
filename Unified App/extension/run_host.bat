@echo off
rem Keep __pycache__ out of this folder - Chrome refuses to load extensions
rem containing underscore-prefixed directories.
set PYTHONDONTWRITEBYTECODE=1
set "LOG=%~dp0host_log.txt"
set "HOST=%~dp0native_host.py"
set "PY="
if defined PYTHON_EXE if exist "%PYTHON_EXE%" set "PY=%PYTHON_EXE%"
if not defined PY for /f "delims=" %%P in ('where python 2^>nul') do if not defined PY set "PY=%%P"
if not defined PY for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python*") do if exist "%%D\python.exe" if not defined PY set "PY=%%D\python.exe"
>> "%LOG%" echo [%date% %time%] host launch ^(python=%PY%^)
if not defined PY (
  >> "%LOG%" echo [%date% %time%] ERROR: python not found on PATH
  exit /b 1
)
"%PY%" "%HOST%" 2>> "%LOG%"
>> "%LOG%" echo [%date% %time%] host exited code %errorlevel%
