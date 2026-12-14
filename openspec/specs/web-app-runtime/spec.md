# web-app-runtime Specification

## Purpose

Define el comportamiento operativo de la web demo ByteTicket: cómo se levanta junto al resto de la plataforma, cómo reporta su salud, qué registra y qué política de caché aplica a sus páginas.

## Requirements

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

### Requirement: Sesiones en Redis con base y prefijo propios
La web SHALL guardar las sesiones en el Redis de Compose usando una base y un prefijo de claves propios, de modo que no colisionen con otros usos, y SHALL responder 503 con un mensaje de sesión no disponible (sin error 500 ni traza) cuando Redis no responda.

#### Scenario: Claves de sesión aisladas
- **GIVEN** un usuario que inicia sesión
- **WHEN** se inspeccionan las claves de Redis
- **THEN** la sesión se encuentra en la base 1 bajo el prefijo `byteticket:session:` y no hay claves de la web en la base 0

#### Scenario: Redis caído
- **GIVEN** Redis sin respuesta
- **WHEN** un usuario abre una página que requiere la sesión
- **THEN** la web responde 503 con el mensaje de sesión no disponible y el `request_id`

### Requirement: Marca ByteTicket
La web SHALL presentarse como ByteTicket: el título de cada página SHALL terminar en "ByteTicket" y el encabezado visible SHALL mostrar el nombre ByteTicket con un enlace al inicio.

#### Scenario: Título y encabezado
- **WHEN** un visitante abre el listado de eventos
- **THEN** el título de la página termina en "ByteTicket" y el encabezado muestra "ByteTicket"

#### Scenario: Página de error
- **WHEN** la web muestra una página de error
- **THEN** conserva el encabezado y el título con "ByteTicket"

### Requirement: Endpoint de salud
La web SHALL exponer `GET /health` que responde 200 con el estado de la propia web sin depender de la disponibilidad del Gateway ni de Redis.

#### Scenario: Gateway caído
- **GIVEN** un Gateway que no responde
- **WHEN** se consulta `GET /health` de la web
- **THEN** responde 200

#### Scenario: Redis caído
- **GIVEN** Redis sin respuesta
- **WHEN** se consulta `GET /health` de la web
- **THEN** responde 200

### Requirement: Bitácora estructurada por request
La web SHALL registrar exactamente una línea JSON por request atendido, incluyendo `request_id`, método, ruta (plantilla), estado y duración en milisegundos, y MUST NOT registrar tokens, contraseñas ni cabeceras `Authorization` o `Cookie`.

#### Scenario: Request con login
- **WHEN** un usuario envía el formulario de login
- **THEN** se registra una línea con `request_id`, `POST`, la ruta de login, el estado y `duration_ms`
- **AND** la línea no contiene la contraseña ni los tokens

### Requirement: Sin caché en páginas dinámicas
La web SHALL responder las páginas dinámicas con `Cache-Control: no-store`, para no almacenar contenido personalizado ni de compra en cachés compartidas ni del navegador.

#### Scenario: Página de hold
- **WHEN** el cliente abre la página de su hold
- **THEN** la respuesta incluye `Cache-Control: no-store`
