# web-app-runtime Specification (Delta)

## Purpose

Define el comportamiento operativo de la web demo: cómo se levanta junto al resto de la plataforma, cómo reporta su salud, qué registra y qué política de caché aplica a sus páginas.

## ADDED Requirements

### Requirement: Servicio web en el entorno Docker
La plataforma SHALL levantar la web como servicio `web` de `docker compose`, publicada en un puerto del host configurable, con la URL del Gateway y la clave de sesión tomadas del entorno, y SHALL negarse a arrancar si falta la clave de sesión.

#### Scenario: Arranque con Compose
- **GIVEN** el stack levantado con `docker compose up -d`
- **WHEN** el servicio `web` supera su healthcheck
- **THEN** la página de inicio responde 200 en el puerto publicado

#### Scenario: Falta la clave de sesión
- **GIVEN** la variable de la clave de sesión sin definir
- **WHEN** se intenta arrancar la web
- **THEN** el proceso termina con un error que indica la variable faltante

### Requirement: Endpoint de salud
La web SHALL exponer `GET /health` que responde 200 con el estado de la propia web sin depender de la disponibilidad del Gateway.

#### Scenario: Gateway caído
- **GIVEN** un Gateway que no responde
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
