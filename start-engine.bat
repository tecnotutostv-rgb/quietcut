@echo off
rem Starts QuietCut Engine in a console window on Windows.
chcp 65001 >nul
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo QuietCut is not installed yet. Running install.bat first...
  call "%~dp0install.bat"
  exit /b %ERRORLEVEL%
)

".venv\Scripts\python.exe" engine\install_deps.py
if errorlevel 1 (
  pause
  exit /b 1
)

".venv\Scripts\python.exe" engine\server.py
pause
