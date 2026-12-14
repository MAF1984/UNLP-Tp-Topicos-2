@echo off
rem Levanta todo el stack, espera a que este sano y carga 40 eventos de demo (idempotente).
rem Uso: scripts\setup.bat [--no-seed]
cd /d "%~dp0.."

set "SEED_DEMO=1"
if /i "%~1"=="--no-seed" set "SEED_DEMO=0"

docker info >nul 2>&1
if errorlevel 1 goto sin_docker

docker compose -p byteticket-tp2 -f docker-compose.yml up -d --build --wait
if errorlevel 1 goto sin_salud

if "%SEED_DEMO%"=="1" (
  echo.
  echo ==^> Cargando eventos de demo (idempotente, usar --no-seed para omitir)...
  docker compose -p byteticket-tp2 -f docker-compose.yml exec -T gateway python - < scripts\seed_demo_events.py
  if errorlevel 1 echo ADVERTENCIA: El stack quedo sano, pero fallo la carga inicial de eventos de demo.
)

echo.
echo Listo.
echo   Demo web:  http://localhost:8080
echo   Gateway:   http://localhost:8000/health
echo   Dashboard: http://localhost:3000
pause
exit /b 0

:sin_docker
echo Docker no esta en funcionamiento. Abri Docker Desktop, espera a que diga "running" y volve a ejecutar.
pause
exit /b 1

:sin_salud
echo El stack no quedo sano. Revisa la conexion (el primer build descarga imagenes) y "docker compose logs".
pause
exit /b 1
