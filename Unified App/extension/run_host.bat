@echo off
rem Keep __pycache__ out of this folder - Chrome refuses to load extensions
rem containing underscore-prefixed directories.
set PYTHONDONTWRITEBYTECODE=1
python "%~dp0native_host.py"
