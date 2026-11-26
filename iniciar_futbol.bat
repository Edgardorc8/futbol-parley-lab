@echo off
cd /d "%~dp0"
set PYTHONPATH=%~dp0
echo ============================================================
echo   FUTBOL PARLEY LAB V3 - BACKEND AISLADO (PUERTO 8001)
echo   Directorio: %~dp0
echo ============================================================
python server.py
pause
