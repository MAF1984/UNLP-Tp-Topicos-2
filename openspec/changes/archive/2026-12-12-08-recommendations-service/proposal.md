# Proposal

## Why

La Etapa II incorpora recomendaciones semánticas e inteligentes sobre la cartelera ([ADR 007 rev. 2](../../../docs/adr/007-Sistema%20de%20recomendaciones.md)): el cliente debe poder recibir recomendaciones personalizadas al ingresar al portal según su historial de compras **y** consultar en lenguaje libre (*"algo tranqui para ir con chicos el sábado"*), obteniendo una explicación clara de por qué se recomienda cada evento, sin acoplarse a las bases de `Catalog` ni `Ticketing` y sin comprometer nunca la disponibilidad del portal ni del flujo de compra.

## What Changes

- **Nuevo microservicio `recommendation`** (`src/backend/recommendation/`, puerto interno `8003`, Arquitectura Hexagonal):
  - **Command-side replica + Database per service (ADR 001):** esquema PostgreSQL `reco` (rol `reco_svc`, migraciones Alembic al arrancar) alimentado por consumidores idempotentes de RabbitMQ (`ticketera.events`, Inbox por `(message_id, consumer)`):
    - `catalog.event.published.v1`, `catalog.event.updated.v1`, `catalog.event.cancelled.v1`
    - `ticketing.order.paid.v1`
  - **Indexador vectorial + Hybrid Search (RAG):** cada evento publicado/editado se proyecta en `reco` con su vector de embedding (sobre `title`, `description`, `category`, `participants`, `venue_city`). El retriever combina similitud vectorial (coseno) + búsqueda por palabras clave + señales de perfil (afinidad por categoría/participantes/organizador con decaimiento temporal de 30 días + co-compra batch + popularidad para *cold start*), filtrando siempre eventos no publicados, cancelados, pasados o ya comprados.
  - **LLM con salida estructurada y guardrail anti-alucinación:** detrás del puerto `LLMRerankerPort` (adaptador Gemini `gemini-2.5-flash` rápido + fake determinístico para CI/tests), el modelo recibe **solo los top-k candidatos del retriever** y devuelve JSON validado con Pydantic (`event_id`, `motivo <= 140 chars`, `afinidad 0..1`). Cualquier `event_id` que no pertenezca al top-k recuperado se descarta antes de responder.
  - **Resiliencia y Circuit Breaker:** timeout + Circuit Breaker hacia el LLM; si el LLM falla, tarda demasiado o no hay API key, responde `200 OK` con el **top-k del retriever/afinidad sin explicación** (`motivo: null`, `degraded: true`).
  - **Caché Redis (TTL 10 min) y privacidad:** caché por usuario/consulta y populares (degrada a Postgres si Redis cae); endpoints `GET/PATCH /recommendations/preferences` (opt-out) y `DELETE /recommendations/preferences/history` sin PII.
  - **Observabilidad extendida (ADR 005 & ADR 013):** logs JSON con `traceparent`, `llm_ms` y `llm_tokens` + endpoint interno `GET /metrics` (Prometheus).
  - **Contrato OpenAPI:** `docs/api/recommendation.openapi.yaml` validado en CI.
- **Enriquecimiento retrocompatible de `ticketing.order.paid.v1`:** sumar `user_id` y `event_id` al payload en `ticketing_app/application/payment_events_handler.py`.
- **Integración en API Gateway y ByteTicket Web:**
  - Rutas en `gateway_app/infrastructure/route_table.py`: `GET /recommendations` (soporta `?q=` y `?limit=`, pública con JWT opcional) y `GET/PATCH/DELETE /recommendations/preferences` (autenticadas), con timeout dedicado en `HttpxUpstreamProxy`.
  - Bloque **"Recomendados para vos"** + caja de recomendación en lenguaje libre (`?q=`) en la Home de ByteTicket (`src/frontend/`) con motivo por tarjeta, controles de preferencias/opt-out y degradación silenciosa si `recommendation` no responde.
- **Fuera de alcance explícito:** asistente conversacional con tools y `interrupt_on` (se aborda en un change separado `10-assistant-agent`), GraphRAG y entrenamiento/fine-tuning de modelos.

## Capabilities

### New Capabilities
- `recommendation-engine`: microservicio RAG híbrido + perfil (ingesta idempotente e indexación vectorial, hybrid search, LLM con salida estructurada y anti-alucinación, circuit breaker con degradación a top-k, caché Redis 10 min, privacidad/opt-out y observabilidad con tokens/latencia LLM).

### Modified Capabilities
<!-- Las rutas del Gateway y la Home de ByteTicket se amplían de forma aditiva y retrocompatible. -->

## Impact

- **Bounded Contexts:** nuevo servicio `recommendation` (`src/backend/recommendation/`, esquema `reco`); enriquecimiento aditivo de 2 campos en `ticketing.order.paid.v1`; rutas y upstream en `gateway`; bloque de recomendaciones y preferencias en `src/frontend/`.
- **ADRs:** implementa **ADR 007 (rev. 2)**, respetando ADR 001, ADR 004, ADR 005, ADR 009 y ADR 013.
- **Infraestructura y CI:** `docker-compose.yml`, `docker/init-db/02-service-roles.sql` (`reco_svc`), `docker/observability/prometheus/prometheus.yml`, `docker/observability/grafana/provisioning/dashboards/byteticket-trace-logs.json`, `docker/test-runner.Dockerfile`, `pyproject.toml`, `.github/workflows/pr-pipeline.yml`, `sonar-project.properties`, `docs/api/recommendation.openapi.yaml`.
- **Rama:** `E2-feature/08-recommendations-service` (Lane Code — requiere Issue en GitHub antes del PR a `Development`).
