# Proposal

## Why

En la Etapa I se implementó la bitácora HTTP estructurada del ADR 005 en el API Gateway, pero el resto de los microservicios quedó heterogéneo: `identity` y `catalog` emiten texto plano de Uvicorn, `ticketing` y `payments` ignoran `traceparent` (usan `X-Request-ID` como `trace_id`, con `timestamp` numérico y sin `service`/`outcome`), y `web` no genera ni propaga `traceparent` y usa nombres de campo distintos (`status`, `user_role`). Además, no existe una consola centralizada para consultar trazas entre servicios ni ver histogramas de latencia (`p50`/`p95`/`p99`) y tasas de error en vivo.

Para la Etapa II y la preparación del *stress test* de Etapa III (ADR 012), necesitamos unificar la instrumentación en los 6 servicios y sumar un stack de observabilidad reproducible en Docker (**Grafana + Loki + Grafana Alloy + Prometheus**) con dashboards pre-provisionados listos en `http://localhost:3000`.

## What Changes

- **Instrumentación unificada en los 6 servicios (`web`, `gateway`, `identity`, `catalog`, `ticketing`, `payments`):**
  - Middleware local por servicio (sin romper el aislamiento *share-nothing* de ADR 001 ni `import-linter`) que emite una línea JSON sanitizada a `stdout` con el esquema del ADR 005 (`timestamp` ISO 8601 UTC, `service`, `request_id`, `trace_id`, `method`, `path`, `route`, `status_code`, `duration_ms`, `outcome`, y `auth_ms`/`user_id`/`role` cuando aplican).
  - Propagación W3C `traceparent` y `X-Request-ID` de punta a punta (`web -> gateway -> servicios -> payments` y eventos Outbox/RabbitMQ).
  - Exposición de `GET /metrics` interno en cada servicio con `prometheus-client` (`http_server_duration_seconds`, `http_requests_total` y `http_auth_duration_seconds` en Gateway), manteniendo `GET /metrics` bloqueado (`404`) en el Gateway público.
- **Stack de observabilidad en `docker-compose.yml` (ADR 013):**
  - Servicios `loki`, `alloy`, `prometheus` y `grafana` (`:3000`, acceso anónimo `Viewer` para demos sin fricción) activos por defecto al ejecutar `scripts/setup.{sh,bat}`, y excluidos de `scripts/test.{sh,bat}`.
  - Provisioning declarativo en `docker/observability/` (datasources Prometheus y Loki + 2 dashboards JSON: *HTTP Metrics & Salud* y *Trace & Log Explorer*).
- **ADR 013:** [`docs/adr/013-Stack de agregación de logs, métricas y dashboard de observabilidad.md`](../../../docs/adr/013-Stack%20de%20agregación%20de%20logs,%20métricas%20y%20dashboard%20de%20observabilidad.md).

## Capabilities

### New Capabilities
- `observability-stack`: esquema JSON unificado, propagación `traceparent`/`X-Request-ID`, métricas Prometheus por servicio y stack Grafana + Loki + Alloy + Prometheus pre-provisionado en Docker.

### Modified Capabilities
- `local-environment`: el script de arranque (`scripts/setup.sh` / `setup.bat`) también informa la URL del dashboard de Grafana (`http://localhost:3000`), mientras `scripts/test.{sh,bat}` mantiene excluidos los contenedores de observabilidad.

## Impact

- **Bounded Contexts:** todos los servicios (`web`, `gateway`, `identity`, `catalog`, `ticketing`, `payments`) únicamente en su capa `infrastructure` (middlewares, clientes HTTP y dependencias). Sin cambios en el dominio ni en esquemas de PostgreSQL.
- **ADRs:** nuevo **ADR 013** (complementa al ADR 005 sin contradecirlo; cumple el uso de histogramas `http_server_duration_seconds` en lugar de parsear logs para latencias).
- **Archivos principales:** middlewares y `requirements.txt`/`requirements.lock` de los 6 servicios, `docker/observability/**`, `docker-compose.yml`, `scripts/setup.{sh,bat}`, `sonar-project.properties` (exclusiones CPD si aplica en middlewares de infraestructura), `src/backend/tests/` y `src/frontend/tests/`.
- **Rama:** `E2-feature/09-observability-logs-dashboard` (Lane Code — requiere Issue en GitHub antes del PR a `Development`).
