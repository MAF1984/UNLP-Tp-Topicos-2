# Spec Delta

## MODIFIED Requirements

### Requirement: Servicio web en el entorno Docker
La plataforma SHALL levantar la web (ByteTicket) como servicio `web` de `docker compose`, publicada en un puerto del host configurable, con la URL del Gateway, la clave de sesión y la URL de Redis tomadas del entorno, ejecutando Gunicorn con múltiples workers (`--workers` ≥ 2 por defecto, configurable mediante `WEB_WORKERS`), y SHALL negarse a arrancar si falta la clave de sesión.

#### Scenario: Arranque con Compose
- **GIVEN** el stack levantado con `docker compose up -d`
- **WHEN** el servicio `web` supera su healthcheck
- **THEN** la página de inicio responde 200 en el puerto publicado

#### Scenario: Falta la clave de sesión
- **GIVEN** la variable de la clave de sesión sin definir
- **WHEN** se intenta arrancar la web
- **THEN** el proceso termina con un error que indica la variable faltante

#### Scenario: Ejecución con múltiples workers
- **GIVEN** la imagen Docker del servicio `web` construida con su `Dockerfile` por defecto
- **WHEN** el contenedor arranca sin sobrescribir `WEB_WORKERS`
- **THEN** el servidor WSGI se ejecuta con al menos 2 procesos worker compartiendo la sesión y el lock de renovación en Redis
