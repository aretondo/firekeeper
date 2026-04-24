@echo off
:: run.bat — Inicia o Firekeeper (interface Streamlit)
cd /d "%~dp0"
".venv\Scripts\streamlit.exe" run app.py
pause
