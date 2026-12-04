@echo off
rem Corre linters, validacion OpenAPI, suite completa del backend y suite del frontend en Docker. Uso: scripts\test.bat
cd /d "%~dp0.."

docker info >nul 2>&1
if errorlevel 1 goto sin_docker

echo ==^> Levantando infraestructura de pruebas (postgres, redis, rabbitmq)...
docker compose -p byteticket-tp2 -f docker-compose.yml up -d --wait postgres redis rabbitmq
if errorlevel 1 goto fallo

echo ==^> Ejecutando linters, contratos OpenAPI y suite completa del backend...
docker compose -p byteticket-tp2 -f docker-compose.yml --profile test run --rm --build test-runner
if errorlevel 1 goto fallo

echo ==^> Ejecutando suite del frontend (ByteTicket)...
docker compose -p byteticket-tp2 -f docker-compose.yml run --rm --no-deps --build web pytest -q
if errorlevel 1 goto fallo

echo.
echo Todas las pruebas y validaciones pasaron correctamente.
pause
exit /b 0

:sin_docker
echo Docker no esta en funcionamiento. Abri Docker Desktop, espera a que diga "running" y volve a ejecutar.
pause
exit /b 1

:fallo
echo Fallaron las pruebas o validaciones. Revisa la salida anterior.
pause
exit /b 1
