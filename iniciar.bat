@echo off
setlocal
chcp 65001 >nul
title Audiolibros - no cerrar mientras se usa
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" call "%~dp0instalar.bat" /auto
if not exist ".venv\Scripts\python.exe" (pause & exit /b 1)
rem En una sola linea: una actualizacion puede reemplazar este archivo mientras corre.
".venv\Scripts\python.exe" -X utf8 -c "import sys; print(sys._base_executable)" > ".runtime\python.txt" & set /p PYBASE=<".runtime\python.txt"
("%PYBASE%" lanzador.py || pause) & exit /b
