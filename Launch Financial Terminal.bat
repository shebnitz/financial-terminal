@echo off
title Financial Terminal
cd /d "%~dp0"

rem Everything runs inside one ( ... ) block on purpose: cmd reads a .bat file
rem line by line while it runs, and "git pull" may replace this very file.
rem A block is read in full before it starts, so an update can't confuse it.
(
  echo Fetching the latest version from GitHub...
  git checkout main
  if errorlevel 1 echo [!] Could not switch to main - see the message above. Running the copy already here.
  git pull --ff-only
  if errorlevel 1 echo [!] Update failed - running the copy already on this computer.
  echo Checking Python packages...
  ".venv\Scripts\python.exe" -m pip install --quiet --disable-pip-version-check -r requirements.txt
  echo Starting the app - it opens in your browser. Close this window to stop it.
  ".venv\Scripts\python.exe" -m streamlit run app.py
  pause
  exit /b
)
