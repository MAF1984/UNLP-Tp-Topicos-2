# Tasks — `08-recommendations-service`

## 1. Contrato OpenAPI, infraestructura base y rol de BD

- [x] 1.1 Crear contrato OpenAPI `docs/api/recommendation.openapi.yaml` (`GET /recommendations?q=&limit=`, `GET/PATCH /recommendations/preferences`, `DELETE /recommendations/preferences/history`, `GET /health`) y agregar su validación en `.github/workflows/pr-pipeline.yml`, `docker/test-runner.Dockerfile` y `docs/api/README.md`.
- [x] 1.2 Agregar el rol aislado `reco_svc` (permisos exclusivos sobre esquema `reco`, `search_path = reco`) en `docker/init-db/02-service-roles.sql` de forma idempotente, y configurar el andamiaje de `src/backend/recommendation/` (`Dockerfile`, `requirements.txt`, `alembic.ini`, `alembic/env.py`, migración `0001_initial_reco_schema.py`).
- [x] 1.3 Agregar contratos `import-linter` de `recommendation_app` (aislamiento entre microservicios + dominio puro + application sin infrastructure) en `pyproject.toml`, y registrar `recommendation_app` en `sonar-project.properties`.

## 2. Dominio puro: Hybrid Search, scoring de perfil y Circuit Breaker (TDD)

- [x] 2.1 Escribir en rojo tests unitarios de dominio en `src/backend/tests/recommendation/test_recommendation_scoring.py`: similitud coseno + búsqueda por palabras clave (hybrid search), afinidad por categoría/participantes/organizador con decaimiento temporal (30d), co-compra, fallback por popularidad, exclusión de eventos pasados/cancelados/no publicados/ya comprados, estados del Circuit Breaker del LLM y pureza de dominio.
- [x] 2.2 Implementar `recommendation_app/domain/models.py`, `scoring.py` y `circuit_breaker.py`; verificar tests en verde.

## 3. Casos de uso: ingesta vectorial, pipeline RAG, anti-alucinación y preferencias (TDD)

- [x] 3.1 Escribir en rojo tests de aplicación en `src/backend/tests/recommendation/test_recommendation_services.py`:
  - Ingesta e indexación vectorial de `catalog.event.{published,updated,cancelled}.v1` y `ticketing.order.paid.v1` con idempotencia `(message_id, consumer)`.
  - Pipeline RAG (`?q=` y sin `q`): salida estructurada Pydantic (`motivo <= 140`, `afinidad` en `[0, 1]`), **descarte de `event_id` inventado por el LLM (anti-alucinación)**, degradación a top-k sin explicación (`degraded: true`) cuando el LLM falla o abre el Circuit Breaker, y caché Redis 10 min con fallback ante caída de Redis.
  - `PreferenceService` (opt-out devuelve solo populares, borrar historial limpia afinidades) y `CoPurchaseJob`.
- [x] 3.2 Implementar `application/ports.py`, `ingestion_service.py`, `recommendation_service.py`, `preference_service.py` y `copurchase_job.py`; verificar tests en verde.

## 4. Enriquecimiento retrocompatible de `ticketing.order.paid.v1` (TDD)

- [x] 4.1 Escribir en rojo test en `src/backend/tests/ticketing/test_payment_events.py` verificando que `ticketing.order.paid.v1` incluye `user_id` y `event_id` junto a los campos previos.
- [x] 4.2 Agregar `user_id` y `event_id` al payload en `ticketing_app/application/payment_events_handler.py`; verificar tests de Ticketing en verde.

## 5. Adaptadores PostgreSQL, Embeddings, LLM, Redis, RabbitMQ y API REST (TDD)

- [x] 5.1 Escribir en rojo tests de API, observabilidad e integración en `src/backend/tests/recommendation/test_recommendation_api.py` y `test_recommendation_postgres_integration.py` (incluyendo `422` de `limit`, `401` en preferencias sin token, alineación de rutas con `docs/api/recommendation.openapi.yaml`, log JSON ADR 005 con `traceparent`, `llm_ms` y `llm_tokens`, `/metrics` Prometheus y persistencia real en esquema `reco`).
- [x] 5.2 Implementar adaptadores PostgreSQL (`infrastructure/db/`), `LocalHashEmbeddingAdapter` + `GeminiEmbeddingAdapter`, `GeminiLLMReranker` + `NoopLLMReranker`, `RedisCacheAdapter`, `RabbitMQConsumer` (`ticketera.events`), `JWKSVerifier`, `background.py`, `RequestLoggingMiddleware` + `/metrics`, rutas HTTP y `recommendation_app/main.py`; verificar tests en verde.

## 6. Integración en API Gateway y ByteTicket Web (TDD)

- [x] 6.1 Escribir en rojo tests en `src/backend/tests/gateway/test_gateway_recommendation_routes.py`: `GET /recommendations` público con propagación de `Authorization` opcional y timeout configurable; `GET/PATCH/DELETE /recommendations/preferences` protegidos (`401` sin token, `200` autenticados).
- [x] 6.2 Registrar upstream `recommendation` en `HttpxUpstreamProxy` y rutas en `gateway_app/infrastructure/route_table.py`; verificar tests en verde.
- [x] 6.3 Escribir en rojo tests en `src/frontend/tests/test_recommendations.py`: la Home `/` muestra la caja *"¿Qué tenés ganas de hacer?"* y las tarjetas recomendadas con su `motivo`, sigue devolviendo HTTP 200 sin error si `recommendation` está caído o excede timeout, y el cliente autenticado puede gestionar opt-out y borrado de historial.
- [x] 6.4 Actualizar `GatewayPort`, `HttpxGatewayClient`, `events.py`, `events.html` y controles de preferencias en `src/frontend/`; verificar suite del frontend en verde.

## 7. Docker Compose, Observabilidad y Cierre

- [x] 7.1 Agregar el servicio `recommendation` a `docker-compose.yml` (migración automática `alembic upgrade head && exec uvicorn`, soporte opcional de `GEMINI_API_KEY`), sumar `recommendation:8003` en `docker/observability/prometheus/prometheus.yml` y `recommendation` en `byteticket-trace-logs.json`, y actualizar `docker/test-runner.Dockerfile` + `.github/workflows/pr-pipeline.yml`.
- [x] 7.2 Correr `scripts/test.sh` / `scripts\test.bat` completo (Ruff, `import-linter`, 5 contratos OpenAPI, suite completa de backend y frontend en verde) y verificar arranque con `scripts/setup.sh` / `scripts\setup.bat`.
- [x] 7.3 Crear script de carga de eventos ficticios de demo (`scripts/seed_demo_events.py`, `scripts/seed_demo.sh` y `scripts/seed_demo.bat`) que registre/loguee un `event_owner` y publique ~10 eventos variados contra el API Gateway real (disparando `catalog.event.published.v1` vía RabbitMQ hacia Ticketing y Recommendation) con documentación en `README.md`.
- [x] 7.4 Actualizar `README.md` y `docs/bitacora.md`, crear el Issue de GitHub (*Lane Code*) y archivar el change antes del PR a `Development`.
