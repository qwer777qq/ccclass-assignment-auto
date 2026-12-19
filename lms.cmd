@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Run scripts\setup.ps1 first.
  exit /b 1
)
".venv\Scripts\python.exe" -m lms_review %*
