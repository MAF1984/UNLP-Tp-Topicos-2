# observability-stack Specification

## Purpose

Define la instrumentación HTTP unificada (logs JSON sanitizados, propagación W3C `traceparent`/`X-Request-ID` y métricas Prometheus) en todos los servicios de ByteTicket, junto con el stack local de agregación y visualización (Grafana, Loki, Grafana Alloy y Prometheus) pre-provisionado en Docker.

## Requirements

### Requirement: Bitácora JSON unificada en todos los servicios
Todos los servicios (`web`, `gateway`, `identity`, `catalog`, `ticketing`, `payments`) SHALL emitir en `stdout` exactamente un registro JSON por solicitud HTTP con `timestamp` (ISO 8601 UTC), `service`, `request_id`, `trace_id`, `method`, `path` (sin query string), `route` (plantilla o `null`), `status_code`, `duration_ms` y `outcome` (`OK`, `AUTH_FAILED`, `CLIENT_ERROR`, `SERVER_ERROR`, `ABORTED`), aplicando sanitización por lista blanca.

#### Scenario: Registro homogéneo en respuesta exitosa
- **WHEN** cualquiera de los 6 servicios responde HTTP 200 o 201 a una solicitud válida
- **THEN** emite una única línea JSON en `stdout` con `service` igual al nombre del servicio, `timestamp` ISO 8601 UTC, `status_code` numérico, `duration_ms` >= 0 y `outcome: "OK"`

#### Scenario: Registro sanitizado ante errores y excepciones
- **WHEN** un servicio responde HTTP 401, 403, 404, 409, 422 o lanza una excepción no controlada (HTTP 500)
- **THEN** emite igualmente un registro JSON con el `status_code` real y `outcome` correspondiente (`AUTH_FAILED`, `CLIENT_ERROR` o `SERVER_ERROR`), sin incluir `Authorization`, `Cookie`, contraseñas, tokens, query strings ni `str(e)` con datos internos (solo clase de excepción)

### Requirement: Propagación end-to-end de traceparent W3C y X-Request-ID
Cada servicio SHALL aceptar un header `traceparent` válido (`^00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}$`) y un `X-Request-ID` válido (`^[A-Za-z0-9._-]{1,64}$`), generarlos si faltan o son inválidos, devolver ambos en la respuesta HTTP y propagarlos en llamadas salientes (HTTP y eventos Outbox/RabbitMQ).

#### Scenario: Correlación Web -> Gateway -> Microservicio
- **WHEN** `web` recibe una solicitud del navegador y llama al `gateway`, que a su vez consulta a `identity`, `catalog` o `ticketing` (y `ticketing` a `payments`)
- **THEN** todos los logs JSON generados durante la solicitud comparten exactamente el mismo `trace_id` (32 hex) y el mismo `request_id`

#### Scenario: Propagación al Outbox de Ticketing y Payments
- **WHEN** `ticketing` o `payments` crea un evento en su tabla `outbox` durante una solicitud que llegó con `traceparent` válido
- **THEN** el `trace_id` almacenado en el evento corresponde al `trace_id` de 32 hex del `traceparent` (y no al `X-Request-ID`)

### Requirement: Métricas HTTP Prometheus por servicio
Cada uno de los 6 servicios SHALL exponer un endpoint interno `GET /metrics` (HTTP 200, formato Prometheus text) registrando el histograma `http_server_duration_seconds{service,route,method,status_class}` y el contador `http_requests_total{service,route,method,status_code,outcome}`, más `http_auth_duration_seconds{service,outcome}` en el Gateway; el endpoint `/metrics` SHALL NOT estar expuesto públicamente en la tabla de rutas del API Gateway.

#### Scenario: Scrape interno de métricas
- **WHEN** Prometheus consulta `GET /metrics` directamente en un servicio sobre la red interna `ticketera-network` tras procesarse solicitudes
- **THEN** el servicio responde HTTP 200 conteniendo `http_server_duration_seconds_bucket` y `http_requests_total` con el label `service` correcto y sin cardinalidad explosiva en `route` (usa plantilla, no path con UUIDs)

#### Scenario: Bloqueo de /metrics en el borde público
- **WHEN** un cliente externo solicita `GET /metrics` al API Gateway
- **THEN** el Gateway responde HTTP 404 (denegación por defecto) y no expone métricas internas

### Requirement: Stack de observabilidad pre-provisionado en Docker Compose
El archivo `docker-compose.yml` SHALL definir los servicios `loki`, `alloy`, `prometheus` y `grafana` (puerto host `${GRAFANA_PORT:-3000}`) activos por defecto en el arranque normal, con datasources (`Prometheus` y `Loki`) y 2 dashboards pre-provisionados en `docker/observability/`, acceso anónimo `Viewer` en Grafana y recolección limitada a contenedores del proyecto `byteticket-tp2`.

#### Scenario: Dashboards listos sin configuración manual
- **WHEN** se levanta el stack con `scripts/setup.sh` o `scripts/setup.bat` y se abre `http://localhost:3000`
- **THEN** Grafana responde HTTP 200 sin exigir login manual para visualización (`Viewer`) y muestra los dashboards *ByteTicket — HTTP Metrics & Salud* (latencias p50/p95/p99, `duration_ms` vs `auth_ms`, tasas 2xx/4xx/409/5xx) y *ByteTicket — Trace & Log Explorer* (filtro por `trace_id` y `request_id`)

#### Scenario: Exclusión en la suite de pruebas local
- **WHEN** se ejecuta `scripts/test.sh` o `scripts/test.bat`
- **THEN** los servicios `loki`, `alloy`, `prometheus` y `grafana` SHALL NOT iniciarse para correr las pruebas automatizadas

### Requirement: Métricas de la sala de espera en Prometheus
Prometheus SHALL scrapear el endpoint `GET /metrics` del servicio `waiting-room`, de modo que `waiting_room_queue_length`, `waiting_room_active` y `waiting_room_admitted_total` puedan consultarse y graficarse en Grafana.

#### Scenario: Target de la sala de espera activo
- **GIVEN** el stack levantado con `waiting-room` sano
- **WHEN** se consulta `up{job="waiting-room"}` en Prometheus
- **THEN** el valor es 1

#### Scenario: Métricas de la cola disponibles
- **GIVEN** usuarios en la cola de un evento
- **WHEN** se consulta `waiting_room_queue_length` en Prometheus
- **THEN** devuelve la longitud de la cola de ese evento

### Requirement: Tablero de la prueba de estrés
Grafana SHALL provisionar automáticamente un tablero "ByteTicket — Stress test RNF" con, como mínimo, el p95 de latencia por servicio, la tasa de respuestas 5xx, el hit ratio de la caché, la longitud de la cola, los compradores activos y las admisiones por segundo de la sala de espera.

#### Scenario: Tablero provisionado
- **WHEN** Grafana arranca con el aprovisionamiento por archivos
- **THEN** el tablero "ByteTicket — Stress test RNF" existe sin importarlo a mano y todos sus paneles consultan métricas existentes

#### Scenario: Paneles con datos durante la carga
- **GIVEN** una corrida de la suite en curso
- **WHEN** se abre el tablero
- **THEN** cada panel muestra una serie con datos (el de 5xx puede valer 0 si no hubo errores)
