@echo off
cd /d "%~dp0"
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0run.ps1"
if errorlevel 1 (
  echo.
  echo O Capi Voz nao conseguiu iniciar. Leia a mensagem acima.
  pause
)
