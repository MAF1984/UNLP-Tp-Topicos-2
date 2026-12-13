@echo off
rem Carga 20 eventos ficticios variados en el ecosistema levantado (pasa por API Gateway -> Catalog -> RabbitMQ -> Ticketing & Recommendation).
setlocal
cd /d "%~dp0\.."

echo ==^> Cargando eventos de demo via API Gateway (Docker-Only)...
docker compose exec -T gateway python - < scripts\seed_demo_events.py
if errorlevel 1 (
    echo.
    echo Error al cargar los eventos de demo. Verifica que el stack este levantado con scripts\setup.bat.
    exit /b 1
)
