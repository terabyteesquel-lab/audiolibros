@echo off
setlocal
chcp 65001 >nul
title Instalar Audiolibros
cd /d "%~dp0"
echo.
echo   Preparando Audiolibros. La primera vez tarda unos minutos y necesita internet.
echo   Todo queda dentro de esta carpeta: no cambia nada mas en Windows.
echo.
if not exist ".runtime" mkdir ".runtime"
set "UV_PYTHON_INSTALL_DIR=%~dp0.runtime\python"
set "UV_CACHE_DIR=%~dp0.runtime\cache"
set "UV_PYTHON_PREFERENCE=only-managed"
if exist ".runtime\uv.exe" goto librerias

echo   1 de 2 - Bajando el instalador de Python...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0instalar-uv.ps1"
if errorlevel 1 goto error

:librerias
echo   2 de 2 - Instalando Python, la voz, el lector de PDF y ffmpeg...
".runtime\uv.exe" sync --frozen --no-dev
if errorlevel 1 goto error
".venv\Scripts\python.exe" -c "import app.main, imageio_ffmpeg; imageio_ffmpeg.get_ffmpeg_exe()"
if errorlevel 1 goto error
echo.
echo   Listo. Ahora abri la app con iniciar.bat
echo.
if not "%~1"=="/auto" pause
exit /b 0

:error
echo.
echo   No se pudo terminar la instalacion. Revisa la conexion a internet y ejecuta instalar.bat de nuevo.
echo   Si el antivirus muestra un aviso, permiti los archivos de esta carpeta.
echo.
if not "%~1"=="/auto" pause
exit /b 1
