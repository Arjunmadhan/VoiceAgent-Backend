@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo The backend virtual environment is missing. Run python -m venv .venv, then install requirements.txt with that environment.
    exit /b 1
)
".venv\Scripts\python.exe" -m uvicorn app:app --reload --port 8000 %*
exit /b %errorlevel%
