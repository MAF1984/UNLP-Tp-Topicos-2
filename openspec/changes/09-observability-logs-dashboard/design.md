# Design — `09-observability-logs-dashboard`

## Context

Rama `E2-feature/09-observability-logs-dashboard`. Este diseño implementa el [ADR 013](../../../docs/adr/013-Stack%20de%20agregación%20de%20logs,%20métricas%20y%20dashboard%20de%20observabilidad.md) en complemento con el [ADR 005](../../../docs/adr/005-Observabilidad,%20bitácora%20de%20solicitudes%20HTTP%20y%20auditoría.md) y respetando el aislamiento *share-nothing* de microservicios ([ADR 001](../../../docs/adr/001-Arquitectura%20base%20de%20microservicios.md)).

Estado actual detectado en el código:
- `gateway` ya implementa middleware ASGI puro con el esquema JSON completo y propagación W3C `traceparent`.
- `web` (`src/frontend/web_app/observability.py`) solo maneja `X-Request-ID`, usa `status`/`user_role`, no genera `traceparent` ni emite `timestamp`/`service`/`outcome`.
- `ticketing` y `payments` (`request_logging.py`) usan `X-Request-ID` como `trace_id`, emiten `timestamp` float (`time.time()`), omiten `service`/`route`/`outcome`, y en `except` loguean `str(e)`.
- `identity` y `catalog` carecen de middleware HTTP estructurado.
- Ningún servicio expone aún el histograma `http_server_duration_seconds` del ADR 005 ni existe stack centralizado de logs/métricas en Compose.

## Goals / Non-Goals

**Goals:**
- Esquema JSON idéntico (ADR 005) en los 6 servicios (`web`, `gateway`, `identity`, `catalog`, `ticketing`, `payments`).
- Propagación W3C `traceparent` y `X-Request-ID` end-to-end (`web -> gateway -> servicios -> payments` y Outbox/RabbitMQ).
- Métricas Prometheus (`http_server_duration_seconds`, `http_requests_total`, `http_auth_duration_seconds` en Gateway) en `GET /metrics` interno por servicio.
- Stack **Grafana (`:3000`) + Loki + Grafana Alloy + Prometheus** en `docker-compose.yml` con datasources y 2 dashboards pre-provisionados en Git.
- Activo por defecto en `scripts/setup.{sh,bat}` (login anónimo `Viewer` en Grafana) y excluido de `scripts/test.{sh,bat}`.

**Non-Goals:**
- OpenTelemetry Tracing distribuido con Tempo/Jaeger (la correlación se cubre con `trace_id` W3C en Loki; Tempo puede sumarse en Etapa III si se requiere *flamegraph* de spans).
- Alerting externo (PagerDuty/Slack/email).
- Modificar `audit_log` de negocio o tablas de PostgreSQL.
- Exponer `/metrics`, Prometheus o Loki hacia el exterior de forma productiva (en Compose solo Grafana publica `:3000` en host; Loki y Prometheus quedan en red interna o con puertos opcionales de depuración).

## Decisions

### 1. Aislamiento Hexagonal y *Share-Nothing* (ADR 001)
- Toda la instrumentación vive estrictamente en la capa `infrastructure` de cada servicio (middlewares ASGI/Flask y métricas); las capas `domain` y `application` no importan `prometheus_client`, `starlette` ni `flask`.
- Cada microservicio mantiene su módulo de observabilidad local (sin crear paquetes compartidos entre servicios, respetando `import-linter`). Las similitudes estructurales en `infrastructure/api/middlewares/` se contemplan en `sonar.cpd.exclusions` de `sonar-project.properties`.

### 2. Esquema JSON unificado y sanitización (ADR 005)
Todos los servicios emiten una única línea JSON a `stdout` con:
```json
{
  "timestamp": "2026-12-12T12:00:00.123456+00:00",
  "service": "ticketing",
  "request_id": "550e8400-e29b-41d4-a716-446655440000",
  "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736",
  "method": "POST",
  "path": "/holds",
  "route": "/holds",
  "status_code": 201,
  "duration_ms": 14.32,
  "outcome": "OK"
}
```
- `gateway` conserva además `auth_ms`, `user_id` y `role`.
- `web` incluye `role` (en lugar de `user_role`) y `status_code` (en lugar de `status`), manteniendo compatibilidad con sus tests actualizados.
- Ante excepciones no controladas se registra únicamente `error_type: type(exc).__name__` (nunca `str(exc)`).
- El endpoint `GET /metrics` se excluye del log de acceso HTTP para evitar ruido por el *scrape* cada 10 s de Prometheus.

### 3. Propagación W3C `traceparent`
- Validación: `^00-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}$`. Si falta o es inválido, se genera `00-{32hex}-{16hex}-01`.
- `web` (`HttpxGatewayClient`) envía `X-Request-ID` y `traceparent` en cada request al Gateway.
- `gateway` reenvía ambos headers a `identity`, `catalog` y `ticketing` (ya implementado; se verifica cobertura).
- `ticketing` y `payments` extraen el `trace_id` de 32 hex del `traceparent` en `trace_id_var` (para Outbox/RabbitMQ) y `ticketing` propaga `traceparent` + `X-Request-ID` en `HttpPaymentsClient` hacia `payments`.

### 4. Métricas Prometheus y protección de `/metrics`
- Dependencia: `prometheus-client` en los 5 `requirements.txt` del backend y pineada con hash en `src/frontend/requirements.lock` (y `docker/test-runner.Dockerfile`).
- Métricas por servicio:
  - `http_server_duration_seconds` (`Histogram`, labels: `service`, `route`, `method`, `status_class` con valores `2xx`/`3xx`/`4xx`/`5xx`).
  - `http_requests_total` (`Counter`, labels: `service`, `route`, `method`, `status_code`, `outcome`).
  - En `gateway`: `http_auth_duration_seconds` (`Histogram`, labels: `service`, `outcome`).
- **Seguridad en el borde (Gateway):** en `gateway_app`, `GET /metrics` se sirve solo en un puerto interno de administración o mediante comprobación de red/ruta — mejor aún y más simple: en `gateway_app/infrastructure/api/middleware.py` la tabla `ROUTE_TABLE` **no** incluye `/metrics` (denegación por defecto -> `404` desde cualquier cliente externo), mientras Prometheus realiza el scrape sobre el puerto interno dedicado `METRICS_PORT=9100` (o app ASGI de métricas en `:9100` iniciada con `prometheus_client.start_http_server(9100)` en `gateway`, que solo expone `9100` internamente en `ticketera-network`, nunca publicado al host!).
  - *Ventaja enorme:* `GET http://localhost:8000/metrics` siempre devuelve `404` (cero riesgo de exposición pública) y Prometheus scrapea `gateway:9100/metrics` + `{identity:8001, catalog:8002, ticketing:8000, payments:8000, web:8080}/metrics` en la red interna!

### 5. Stack en `docker-compose.yml` y Provisioning en `docker/observability/`

```text
docker/observability/
  alloy/
    config.alloy                     # discovery.docker filtrado por label com.docker.compose.project=byteticket-tp2 -> loki.write
  loki/
    loki-config.yaml                 # modo monolithic (single-binary), storage TSDB local en /loki
  prometheus/
    prometheus.yml                   # scrape_interval: 10s a los 6 targets internos
  grafana/
    provisioning/
      datasources/
        datasources.yml              # Prometheus (default) + Loki (con derivedField trace_id)
      dashboards/
        dashboards.yml               # apunta a /var/lib/grafana/dashboards
        byteticket-http-metrics.json # RPS, p50/p95/p99, duration_ms vs auth_ms, tasas 2xx/4xx/409/5xx
        byteticket-trace-logs.json   # filtros trace_id / request_id / service / outcome + tabla cronologica
```

- Imágenes fijadas con tags de versión estables (`grafana/loki:3.3.2`, `grafana/alloy:v1.5.1`, `prom/prometheus:v3.0.1`, `grafana/grafana:11.4.0`).
- Volúmenes en `docker-compose.yml`: `loki_data`, `prometheus_data`, `grafana_data` (se limpian junto al proyecto con `scripts/reset.{sh,bat}`).
- Grafana:
  - `GF_AUTH_ANONYMOUS_ENABLED=true`, `GF_AUTH_ANONYMOUS_ORG_ROLE=Viewer`, `GF_DASHBOARDS_DEFAULT_HOME_DASHBOARD_PATH=/var/lib/grafana/dashboards/byteticket-http-metrics.json`.
  - Puerto host: `${GRAFANA_PORT:-3000}:3000`.
  - Healthcheck: `wget -qO- http://localhost:3000/api/health || exit 1` (para que `scripts/setup` con `--wait` espere a que Grafana esté listo).

## Flujo de Observabilidad (Secuencia)

```mermaid
sequenceDiagram
    autonumber
    participant B as Navegador
    participant W as ByteTicket Web (:8080)
    participant G as API Gateway (:8000)
    participant T as Ticketing (:8000)
    participant P as Payments (:8000)
    participant A as Alloy + Loki
    participant PR as Prometheus
    participant GR as Grafana (:3000)

    B->>W: POST /hold/confirm
    Note over W: Genera/valida X-Request-ID y traceparent (trace_id)
    W->>G: POST /orders (X-Request-ID, traceparent, Bearer JWT)
    Note over G: Mide auth_ms (JWKS) + duration_ms
    G->>T: POST /orders (X-Request-ID, traceparent)
    Note over T: Guarda trace_id en Outbox (RabbitMQ)
    T->>P: POST /payments (X-Request-ID, traceparent)
    P-->>T: 202 Accepted
    T-->>G: 202 Accepted
    G-->>W: 202 Accepted (X-Request-ID, traceparent)
    W-->>B: 303 Redirect /orders/{id}

    par Recoleccion de Logs (stdout JSON)
        W-->>A: JSON {service:"web", trace_id, duration_ms, outcome}
        G-->>A: JSON {service:"gateway", trace_id, auth_ms, duration_ms}
        T-->>A: JSON {service:"ticketing", trace_id, duration_ms}
        P-->>A: JSON {service:"payments", trace_id, duration_ms}
    and Scrape de Metricas (cada 10s)
        PR->>G: GET gateway:9100/metrics
        PR->>T: GET ticketing:8000/metrics
        PR->>P: GET payments:8000/metrics
        PR->>W: GET web:8080/metrics
    end

    GR->>PR: PromQL (p50/p95/p99, RPS, 4xx/409/5xx)
    GR->>A: LogQL ({service=~".+"} | json | trace_id="...")
```

## Risks / Trade-offs

- **Socket de Docker en Alloy (`/var/run/docker.sock:ro`):** funciona en Linux, macOS y Windows Docker Desktop (WSL2), pero en producción debe reemplazarse por recolección sin socket privilegiado.
- **Overhead en `setup`:** 4 contenedores extra suman ~420 MB de RAM y descarga de imágenes en el primer arranque; `scripts/test.{sh,bat}` no los levanta para mantener rápida la suite de pruebas.
- **Cardinalidad en Prometheus:** el label `route` debe usar siempre la plantilla parametrizada (ej. `/events/{event_id}`, `/orders/{order_id}`) y `"unmatched"` cuando no matchea ninguna ruta, evitando explosión de series temporales por UUIDs.
- **SonarCloud CPD:** al replicar el middleware en cada microservicio por aislamiento *share-nothing*, se agregan las rutas `infrastructure/api/middlewares/**` de `identity` y `catalog` a `sonar.cpd.exclusions` si Sonar reporta duplicación estructural.
