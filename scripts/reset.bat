@echo off
rem Borra los contenedores y TODOS los datos locales del proyecto. Uso: scripts\reset.bat
cd /d "%~dp0.."

docker info >nul 2>&1
if errorlevel 1 goto sin_docker

echo Se van a borrar cuentas, eventos, ordenes, sesiones y colas.
set "RESPUESTA="
set /p "RESPUESTA=Escribi 'si' para continuar: "
if /i not "%RESPUESTA%"=="si" goto cancelado

docker compose -p byteticket-tp2 -f docker-compose.yml down -v
if errorlevel 1 goto fallo
echo Datos borrados. Para levantar de nuevo: scripts\setup.bat
pause
exit /b 0

:cancelado
echo Cancelado: no se borro nada.
pause
exit /b 0

:sin_docker
echo Docker no esta en funcionamiento. Abri Docker Desktop y volve a ejecutar.
pause
exit /b 1

:fallo
echo No se pudieron borrar los datos. Revisa el error de arriba.
pause
exit /b 1
