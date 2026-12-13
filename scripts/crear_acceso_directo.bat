@echo off
setlocal EnableExtensions
title Safari Pilar - Crear Acceso Directo en Escritorio

for %%I in ("%~dp0..") do set "SAFARI_ROOT=%%~fI"
set "TARGET_BAT=%SAFARI_ROOT%\scripts\iniciar_safari_pilar.bat"
set "ICON_PATH=%SAFARI_ROOT%\static\img\global\safari_pilar.ico"

if not exist "%TARGET_BAT%" (
    echo [ERROR] No se encontro "%TARGET_BAT%".
    pause
    exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -Command "$desktop = [Environment]::GetFolderPath('Desktop'); $lnkPath = Join-Path $desktop 'Safari Pilar.lnk'; $wsh = New-Object -ComObject WScript.Shell; $lnk = $wsh.CreateShortcut($lnkPath); $lnk.TargetPath = $env:TARGET_BAT; $lnk.WorkingDirectory = $env:SAFARI_ROOT; if (Test-Path $env:ICON_PATH) { $lnk.IconLocation = ($env:ICON_PATH + ',0') }; $lnk.Description = 'Iniciar Venta Safari en 1 clic'; $lnk.Save(); Write-Output ('[OK] Acceso directo creado en: ' + $lnkPath)"

if errorlevel 1 (
    echo [ERROR] No se pudo crear el acceso directo en el Escritorio.
    pause
    exit /b 1
)

echo.
echo Ya puedes abrir Safari Pilar con doble clic desde tu Escritorio.
pause
