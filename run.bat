@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo Creating local virtual environment...
  python -m venv .venv
  if errorlevel 1 goto :error
  echo Installing dependencies...
  ".venv\Scripts\python.exe" -m pip install --upgrade pip
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 goto :error
)

if "%AGENTICS_HOST%"=="" set "AGENTICS_HOST=127.0.0.1"
if "%AGENTICS_PORT%"=="" set "AGENTICS_PORT=8000"

echo Starting Agentics OS at http://%AGENTICS_HOST%:%AGENTICS_PORT%
".venv\Scripts\python.exe" -m uvicorn backend.main:app --host %AGENTICS_HOST% --port %AGENTICS_PORT%
goto :eof

:error
echo.
echo Setup failed. Check that Python 3.10+ is installed and available as "python".
exit /b 1
