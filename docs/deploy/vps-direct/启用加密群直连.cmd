@echo off
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0Enable-VaultHttps.ps1"
set "JIMI_RESULT=%ERRORLEVEL%"
pause
exit /b %JIMI_RESULT%
