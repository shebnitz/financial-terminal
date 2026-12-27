@echo off
title Financial Terminal
cd /d "%~dp0"
".venv\Scripts\python.exe" -m streamlit run app.py
pause
