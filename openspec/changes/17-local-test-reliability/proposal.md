# Proposal

## Why

Al probar `main` (`289c09d`) desde cero aparecieron cuatro fallas (issue #50): el recorrido de devoluciones falla tal como viene, correr la suite borra los eventos locales, dos pruebas de caché fallan de forma intermitente con el stack levantado y los filtros de la cartelera no muestran todas las ciudades.

## What Changes

- `scripts/e2e_refund.sh`, `src/backend/e2e/refund_flow.py` y `bruno/03-refunds` usan por defecto la misma clave de admin que Compose (`AdminSecret123!`).
- El `test-runner` usa una base propia (`ticketera_test`) y bases lógicas de Redis propias para caché y sala de espera, en lugar de las de la aplicación.
- Los desplegables de ciudad y categoría de la Home se arman con todos los eventos publicados, no solo con los de la página actual.

Fuera de alcance: `scripts/e2e_checkout.sh` sigue vaciando las tablas de Ticketing y Payments de la base local; las fechas en UTC (exigidas por la spec `web-event-browsing`) y los estados en inglés no cambian; los E2E no se agregan al CI.

## Capabilities

### New Capabilities

Ninguna.

### Modified Capabilities
- `local-environment`: la suite no debe tocar los datos de la aplicación y el E2E de devoluciones debe correr sin configuración previa.
- `web-event-browsing`: los filtros de ciudad y categoría deben ofrecer todos los valores publicados.

## Impact

- `docker-compose.yml` (entorno de `test-runner`), `src/backend/tests/` (conftest y tests que leen ese entorno).
- `src/frontend/web_app/blueprints/events.py` y sus tests.
- `scripts/e2e_refund.sh`, `src/backend/e2e/refund_flow.py`, `bruno/03-refunds/environments/local.bru`.
- Sin cambios de API, contratos OpenAPI ni esquema. No requiere ADR: no hay decisión estructural (se respeta ADR 001).
