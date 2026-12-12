@echo off
cd /d "%~dp0"
set PY=python
where py >nul 2>nul && set PY=py -3
if not exist .venv\Scripts\python.exe (
  echo Creating virtual environment...
  %PY% -m venv .venv
)
call .venv\Scripts\activate.bat
echo Installing packages (first run takes a minute)...
python -m pip install -q --disable-pip-version-check -r requirements.txt
if not exist .env (
  copy .env.example .env >nul
  echo.
  echo Paste your two API keys into the Notepad window, save, close it, then double-click run.bat again.
  notepad .env
  pause
  exit /b
)
python -m streamlit run app.py
pause
