@echo off
rem QuietCut interactive installer for Windows.
rem 1. Creates .venv (Python 3.10+)
rem 2. Asks whether to install optional local Whisper (for Protect Words & Auto-threshold)
rem 3. Builds and installs the Premiere Pro UXP panel (.ccx)
rem 4. Optionally enables headless background autostart on login
chcp 65001 >nul
cd /d "%~dp0"

echo ============================================================
echo   QuietCut Installer (Premiere Pro Local Silence Cutter)
echo ============================================================
echo.

if exist ".venv\Scripts\python.exe" goto ask_whisper
echo [1/4] Creating Python virtual environment (.venv)...
where py >nul 2>nul
if errorlevel 1 goto try_python
py -3 -m venv .venv
goto check_venv
:try_python
python -m venv .venv
:check_venv
if exist ".venv\Scripts\python.exe" goto ask_whisper
echo.
echo ERROR: Could not create Python virtual environment.
echo Install Python 3.10 or newer from https://www.python.org/downloads/ (check "Add Python to PATH") and try again.
pause
exit /b 1

:ask_whisper
echo.
echo [2/4] Optional Local Whisper (100%% offline, no cloud APIs)
echo   - Enables "Protect words" (never cuts inside quiet words) and "Auto threshold".
echo   - Uses NVIDIA GPU automatically if available, or CPU otherwise.
echo   - Downloads ~1.6 GB model on first use into the models\ folder.
echo   - Choose N for a fast, lightweight FFmpeg-only install.
echo.
set "WHISPER_FLAG=--no-whisper"
set /p "WANT_W=Install local Whisper? [y/N]: "
if /i "%WANT_W%"=="y" set "WHISPER_FLAG=--whisper"
if /i "%WANT_W%"=="yes" set "WHISPER_FLAG=--whisper"
if /i "%WANT_W%"=="s" set "WHISPER_FLAG=--whisper"
if /i "%WANT_W%"=="si" set "WHISPER_FLAG=--whisper"

".venv\Scripts\python.exe" engine\install_deps.py %WHISPER_FLAG%
if errorlevel 1 (
  pause
  exit /b 1
)

echo.
echo [3/4] Packaging and installing QuietCut panel for Premiere Pro...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0package-panel.ps1" -Install
if errorlevel 1 (
  echo WARNING: Automatic panel install did not complete. You can double-click:
  echo   panel\io.github.tecnotutostv.quietcut_premierepro.ccx
)

echo.
echo [4/4] Background Engine Autostart
set /p "WANT_AUTO=Start QuietCut Engine automatically in background on Windows login? [Y/n]: "
if /i "%WANT_AUTO%"=="n" goto manual_note
if /i "%WANT_AUTO%"=="no" goto manual_note

reg add "HKCU\Software\Microsoft\Windows\CurrentVersion\Run" /v "QuietCut Engine" /t REG_SZ /d "\"%~dp0.venv\Scripts\pythonw.exe\" \"%~dp0engine\server.py\" --log \"%~dp0cache\engine.log\"" /f >nul
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name like 'python%'\" | Where-Object { $_.CommandLine -match 'quietcut.*server\.py' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }" >nul 2>nul
start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0engine\server.py" --log "%~dp0cache\engine.log"
echo   Autostart enabled and QuietCut Engine is now running in the background.
echo   (To disable later: run uninstall-autostart.bat)
goto finish

:manual_note
echo   Autostart skipped. Run start-engine.bat whenever you want to use QuietCut.

:finish
echo.
echo ============================================================
echo   Done! Restart Premiere Pro, then open:
echo   Window -^> Extensions (UXP) -^> QuietCut
echo ============================================================
pause
