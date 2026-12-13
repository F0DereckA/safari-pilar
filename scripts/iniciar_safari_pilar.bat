@echo off
title Safari Pilar - Servidor Local Multi-IP (0.0.0.0:8000)
cd /d "C:\Users\pc\Desktop\safari Pilar"

set "CORS_ALLOWED_ORIGINS=http://localhost:8000,http://127.0.0.1:8000,http://127.0.0.2:8000,http://127.0.0.3:8000,http://127.0.0.4:8000,http://127.0.0.5:8000"
set "CSRF_TRUSTED_ORIGINS=http://localhost:8000,http://127.0.0.1:8000,http://127.0.0.2:8000,http://127.0.0.3:8000,http://127.0.0.4:8000,http://127.0.0.5:8000"

cls
echo ============================================================================
echo   SAFARI PILAR - SERVIDOR LOCAL MULTI-DISPOSITIVO (0.0.0.0:8000)
echo ============================================================================
echo.
echo   Abre cada perfil en una ventana lado a lado (cada IP tiene su sesion aislada):
echo     1. Admin  : http://127.0.0.1:8000
echo     2. Cajero : http://127.0.0.2:8000
echo     3. Mesero : http://127.0.0.3:8000
echo     4. Cocina : http://127.0.0.4:8000
echo     5. Barra  : http://127.0.0.5:8000
echo.
echo   Presiona Ctrl+C o cierra esta ventana para detener el servicio.
echo ============================================================================
echo.

py -3.14 manage.py runserver 0.0.0.0:8000
if errorlevel 1 (
    echo.
    echo [ERROR] El servidor se detuvo con error. Revisa el mensaje arriba.
    pause
)
