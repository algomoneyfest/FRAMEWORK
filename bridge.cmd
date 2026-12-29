@echo off
setlocal
python -X utf8 "%~dp0bridge.py" %*
exit /b %errorlevel%
