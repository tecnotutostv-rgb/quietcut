@echo off
rem Removes QuietCut Engine background autostart on Windows and stops any running background instance.
chcp 65001 >nul
reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Run" /v "QuietCut Engine" /f >nul 2>nul
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name like 'python%'\" | Where-Object { $_.CommandLine -match 'quietcut.*server\.py' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }" >nul 2>nul
echo QuietCut background autostart removed and engine stopped.
pause
