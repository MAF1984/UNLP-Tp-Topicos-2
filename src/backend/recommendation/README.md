# Recommendation Service (`recommendation_app`)

Microservicio de **recomendaciones semánticas e inteligentes** de ByteTicket (Etapa II — `08-recommendations-service`, [ADR 007 rev. 2](../../../docs/adr/007-Sistema%20de%20recomendaciones.md)).

## Arquitectura y Responsabilidades
- **Arquitectura Hexagonal estricta** (verificada por `import-linter`) y **Database-per-Service** en el esquema PostgreSQL `reco` con rol limitado `reco_svc` (migraciones Alembic automáticas al arrancar).
- **Command-side replica vía RabbitMQ (`ticketera.events`):** consume de forma idempotente (tabla `reco.inbox_events` por `(message_id, consumer)`) los eventos:
  - `catalog.event.published.v1`, `catalog.event.updated.v1`, `catalog.event.cancelled.v1`
  - `ticketing.order.paid.v1` (enriquecido con `user_id` y `event_id`)
- **Pipeline RAG fijo:**
  1. **Hybrid Search + Perfil:** combina similitud vectorial (coseno) + coincidencia léxica + afinidad de compras (decaimiento 30d) + co-compra batch + popularidad, excluyendo eventos pasados, cancelados, no publicados o ya comprados.
  2. **Re-ranking / Explicación con LLM (`LLMRerankerPort`):** recibe solo los top-k candidatos reales del retriever y exige JSON validado por Pydantic (`event_id`, `motivo <= 140`, `afinidad 0..1`).
  3. **Guardrail anti-alucinación + Circuit Breaker:** descarta cualquier `event_id` que no pertenezca al top-k recuperado; si el LLM falla, excede timeout o no hay API key, responde `200 OK` con `degraded: true` y `motivo: null`.
- **Caché y privacidad:** caché Redis (TTL 10 min, degradando a PostgreSQL si Redis cae) y endpoints de opt-out/borrado de historial sin PII.
- **Observabilidad (ADR 005 & ADR 013):** logs JSON con `traceparent`, `X-Request-ID`, `llm_ms` y `llm_tokens`, más métricas Prometheus en `GET /metrics` (`http_server_duration_seconds`, `llm_request_duration_seconds`, `llm_tokens_total`).

## Endpoints (`docs/api/recommendation.openapi.yaml`)

| Método y Ruta | Auth | Descripción |
| :--- | :---: | :--- |
| `GET /recommendations?q=&limit=5` | Opcional | Recomendaciones por perfil, populares o consulta libre (`limit`: `1..50`) |
| `GET /recommendations/preferences` | Bearer JWT | Consulta si la personalización está activa |
| `PATCH /recommendations/preferences` | Bearer JWT | Activa/desactiva personalización (`{"personalization_enabled": bool}`) |
| `DELETE /recommendations/preferences/history` | Bearer JWT | Elimina historial de compras/afinidades en `reco` e invalida caché |
| `GET /health` | Pública | Healthcheck del servicio y conexión a PostgreSQL |
| `GET /metrics` | Interna | Métricas Prometheus (puerto interno `8003`) |

## Modo Local/Offline vs. Gemini Real (`GEMINI_API_KEY`)
- **Sin `GEMINI_API_KEY` (por defecto):** usa `LocalHashEmbeddingAdapter` + `NoopLLMReranker`. `scripts/setup` y `scripts/test` funcionan 100% sin credenciales.
- **Con `GEMINI_API_KEY` (opcional):** copiar `.env.example` a `.env` (ignorado por Git), pegar la key y reiniciar `docker compose up -d recommendation`. Activa `GeminiEmbeddingAdapter` y `GeminiLLMReranker` (`gemini-2.5-flash`).
