@echo off
setlocal
cd /d "%~dp0"
set "PYTHONIOENCODING=utf-8"
set "PYTHON="
for /f "delims=" %%D in ('dir /b /ad /o-n "C:\Program Files\WindowsApps\OpenAI.CodexPrimaryRuntime.*" 2^>nul') do if not defined PYTHON set "PYTHON=C:\Program Files\WindowsApps\%%D\dependencies\python\python.exe"
if not defined PYTHON set "PYTHON=python"

echo Starting AI Query Lab...
"%PYTHON%" "%~dp0src\app.py"
if errorlevel 1 (
  echo.
  echo AI Query Lab failed to start. Check the error above.
  pause
)
endlocal
