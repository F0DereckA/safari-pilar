@echo off
setlocal EnableExtensions
title Safari Pilar - Inicio Rapido (Cualquier PC)

for %%I in ("%~dp0..") do set "SAFARI_ROOT=%%~fI"
cd /d "%SAFARI_ROOT%"

echo ============================================================================
echo   SAFARI PILAR - INICIO AUTOMATICO PORTABLE
echo ============================================================================
echo   Carpeta del proyecto: %SAFARI_ROOT%
echo.

set "SAFARI_PY="
set "SYS_PY="

if exist "%SAFARI_ROOT%\venv\Scripts\python.exe" (
    set "SAFARI_PY=%SAFARI_ROOT%\venv\Scripts\python.exe"
) else if exist "%SAFARI_ROOT%\.venv\Scripts\python.exe" (
    set "SAFARI_PY=%SAFARI_ROOT%\.venv\Scripts\python.exe"
)

if not defined SAFARI_PY (
    call :detectar_python "py -3.14"
    if not defined SYS_PY call :detectar_python "py -3.13"
    if not defined SYS_PY call :detectar_python "py -3.12"
    if not defined SYS_PY call :detectar_python "py -3.11"
    if not defined SYS_PY call :detectar_python "py -3.10"
    if not defined SYS_PY call :detectar_python "py -3"
    if not defined SYS_PY call :detectar_python "python"
    if not defined SYS_PY call :detectar_python "python3"

    if not defined SYS_PY (
        echo [ERROR] No se encontro Python 3.10 o superior instalado en este equipo.
        echo.
        echo Instala Python 3.14 desde:
        echo   https://www.python.org/downloads/
        echo O ejecuta en PowerShell:
        echo   winget install Python.Python.3.14
        echo.
        pause
        exit /b 1
    )

    "%SYS_PY%" -c "import importlib.util, sys; mods=('django','cryptography','corsheaders','dotenv','openpyxl','docx','tzdata'); raise SystemExit(0 if all(importlib.util.find_spec(m) for m in mods) else 1)" >nul 2>nul
    if not errorlevel 1 (
        set "SAFARI_PY=%SYS_PY%"
    ) else (
        echo [Safari Setup] Creando entorno virtual aislado en venv\ ...
        "%SYS_PY%" -m venv "%SAFARI_ROOT%\venv"
        if errorlevel 1 (
            echo [ERROR] No se pudo crear el entorno virtual en "%SAFARI_ROOT%\venv".
            pause
            exit /b 1
        )
        set "SAFARI_PY=%SAFARI_ROOT%\venv\Scripts\python.exe"
    )
)

echo [Safari Setup] Python activo: %SAFARI_PY%
"%SAFARI_PY%" "%SAFARI_ROOT%\scripts\preparar_entorno.py"
if errorlevel 1 (
    echo.
    echo [ERROR] Fallo la preparacion automatica del entorno. Revisa el mensaje anterior.
    pause
    exit /b 1
)

if not defined ALLOWED_HOSTS set "ALLOWED_HOSTS=localhost,127.0.0.1,127.0.0.2,127.0.0.3,127.0.0.4,127.0.0.5,0.0.0.0"
if not defined CORS_ALLOWED_ORIGINS set "CORS_ALLOWED_ORIGINS=http://localhost:8000,http://127.0.0.1:8000,http://127.0.0.2:8000,http://127.0.0.3:8000,http://127.0.0.4:8000,http://127.0.0.5:8000"
if not defined CSRF_TRUSTED_ORIGINS set "CSRF_TRUSTED_ORIGINS=http://localhost:8000,http://127.0.0.1:8000,http://127.0.0.2:8000,http://127.0.0.3:8000,http://127.0.0.4:8000,http://127.0.0.5:8000"

cls
echo ============================================================================
echo   SAFARI PILAR - SERVIDOR LOCAL MULTI-DISPOSITIVO (0.0.0.0:8000)
echo ============================================================================
echo.
echo   Sistema listo. Abriendo http://127.0.0.1:8000/ en tu navegador...
echo.
echo   Perfiles locales multi-IP (cada IP mantiene su sesion aislada):
echo     1. Admin  : http://127.0.0.1:8000
echo     2. Cajero : http://127.0.0.2:8000
echo     3. Mesero : http://127.0.0.3:8000
echo     4. Cocina : http://127.0.0.4:8000
echo     5. Barra  : http://127.0.0.5:8000
echo.
echo   Presiona Ctrl+C o cierra esta ventana para detener el servidor.
echo ============================================================================
echo.

if not defined SAFARI_NO_BROWSER (
    start "" /b powershell -NoProfile -WindowStyle Hidden -Command "for ($i=0; $i -lt 30; $i++) { try { $c = New-Object Net.Sockets.TcpClient('127.0.0.1', 8000); $c.Close(); Start-Process 'http://127.0.0.1:8000/'; break } catch { Start-Sleep -Milliseconds 400 } }"
)

"%SAFARI_PY%" manage.py runserver 0.0.0.0:8000
if errorlevel 1 (
    echo.
    echo [ERROR] El servidor se detuvo con error. Revisa el mensaje arriba.
    pause
    exit /b 1
)
exit /b 0

:detectar_python
set "CAND=%~1"
for /f "delims=" %%P in ('%CAND% -c "import sys; print(sys.executable if sys.version_info >= (3, 10) else '')" 2^>nul') do (
    if not "%%P"=="" set "SYS_PY=%%P"
)
exit /b 0
