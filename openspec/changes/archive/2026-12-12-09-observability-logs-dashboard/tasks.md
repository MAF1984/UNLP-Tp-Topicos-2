# Tasks — `09-observability-logs-dashboard`

## 1. Dependencias y contratos de observabilidad (TDD)

- [x] 1.1 Agregar `prometheus-client` en `src/backend/{gateway,identity,catalog,ticketing,payments}/requirements.txt`, regenerar `src/frontend/requirements.lock` (con hashes y `--only-binary :all:`) y actualizar `docker/test-runner.Dockerfile`.
- [x] 1.2 Escribir en rojo tests de infraestructura de observabilidad en `src/backend/tests/test_observability_stack.py`: verifica la presencia y sintaxis de `docker/observability/{loki,alloy,prometheus,grafana}` y los 4 servicios (`loki`, `alloy`, `prometheus`, `grafana`) en `docker-compose.yml`, más que `scripts/setup.{sh,bat}` informa `http://localhost:3000` y `scripts/test.{sh,bat}` no levanta observabilidad.

## 2. Gateway: métricas Prometheus en puerto interno

- [x] 2.1 Escribir en rojo tests en `src/backend/tests/gateway/test_gateway_logging.py`: el middleware registra `http_server_duration_seconds`, `http_requests_total` y `http_auth_duration_seconds`; `GET /metrics` público en el Gateway responde HTTP 404.
- [x] 2.2 Instrumentar `gateway_app/infrastructure/api/middleware.py` con `prometheus-client` y exponer el servidor interno de métricas en `METRICS_PORT` (default `9100`, solo en red interna `ticketera-network`); verificar tests en verde.

## 3. Identity y Catalog: middleware JSON + `traceparent` + `/metrics`

- [x] 3.1 Escribir en rojo tests de logging JSON sanitizado, propagación `traceparent`/`X-Request-ID` y `GET /metrics` para `identity` (`src/backend/tests/identity/test_identity_logging.py`) y `catalog` (`src/backend/tests/catalog/test_catalog_logging.py`).
- [x] 3.2 Implementar `RequestLoggingMiddleware` y endpoint interno `GET /metrics` en `identity_app` y `catalog_app` (esquema ADR 005, exclusión de `/metrics` en logs, sanitización sin `str(e)`); actualizar `sonar.cpd.exclusions` si corresponde; verificar tests en verde.

## 4. Ticketing y Payments: alinear `traceparent`, esquema JSON y `/metrics`

- [x] 4.1 Escribir en rojo tests en `src/backend/tests/ticketing/test_ticketing_logging.py` y `src/backend/tests/payments/test_payments_logging.py`: `trace_id` se extrae de `traceparent` (y se guarda así en Outbox), `timestamp` en ISO 8601 UTC, campos `service`/`route`/`outcome`, sanitización sin `str(e)`, propagación `traceparent` en `HttpPaymentsClient` y endpoint `GET /metrics`.
- [x] 4.2 Actualizar `request_logging.py`, `http_payments_client.py` y `main.py` en `ticketing_app` y `payments_app`; verificar tests en verde.

## 5. ByteTicket Web (`src/frontend`): propagar `traceparent`, alinear JSON y `/metrics`

- [x] 5.1 Escribir en rojo / actualizar tests en `src/frontend/tests/test_runtime.py` y `test_gateway_client.py`: `web` genera/propaga `traceparent` + `X-Request-ID` hacia el Gateway, emite el esquema JSON unificado (`timestamp`, `service: "web"`, `trace_id`, `status_code`, `role`, `outcome`) y expone `GET /metrics` (excluido del log de acceso).
- [x] 5.2 Actualizar `src/frontend/web_app/observability.py`, `gateway_client.py` y `blueprints/health.py`; verificar `pytest` del frontend en verde.

## 6. Stack Grafana + Loki + Alloy + Prometheus en Docker Compose

- [x] 6.1 Crear los archivos de configuración declarativa en `docker/observability/`:
  - `loki/loki-config.yaml`
  - `alloy/config.alloy` (filtrado al proyecto `byteticket-tp2`)
  - `prometheus/prometheus.yml` (scrape 10 s de `gateway:9100`, `identity:8001`, `catalog:8002`, `ticketing:8000`, `payments:8000`, `web:8080`)
  - `grafana/provisioning/datasources/datasources.yml`
  - `grafana/provisioning/dashboards/dashboards.yml`, `byteticket-http-metrics.json` y `byteticket-trace-logs.json`
- [x] 6.2 Agregar `loki`, `alloy`, `prometheus` y `grafana` (y volúmenes `loki_data`, `prometheus_data`, `grafana_data`) a `docker-compose.yml`, y actualizar `scripts/setup.sh` y `scripts/setup.bat` para informar `Dashboard: http://localhost:3000`.
- [x] 6.3 Verificar que `test_observability_stack.py` y `test_local_environment.py` pasan en verde.

## 7. Verificación integral y documentación

- [x] 7.1 Levantar el stack completo con `scripts/setup.sh` / `scripts\setup.bat`, ejecutar tráfico real (demo web o `e2e_checkout.sh`) y verificar en `http://localhost:3000` (sin login manual) que ambos dashboards muestran métricas p50/p95/p99, `duration_ms` vs `auth_ms`, errores y correlación de una compra por `trace_id`.
- [x] 7.2 Ejecutar `scripts/test.sh` / `scripts\test.bat` completo (confirmando `ruff`, `lint-imports`, 4 OpenAPI, backend + frontend en verde sin levantar observabilidad).
- [x] 7.3 Actualizar `README.md`, `docs/bitacora.md` (sumando ADR 013 y puerto `3000`) y crear el Issue de GitHub (Lane Code) antes del PR a `Development`.
