@echo off
cd /d "%~dp0"
".venv\Scripts\python.exe" -X utf8 "scripts\wecom_connection_check.py"
pause
